---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/core/core/execution/event"
  - "yscb/source/core/core/execution/lifecycle"
  - "yscb/source/core/core/execution/rpc"
  - "yscb/source/core/core/execution/runtime"
  - "yscb/source/core/core/execution/daemon"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./reference.md"
  - "./surface.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-31"
---

# Domain 5：執行、RPC 與常駐調度域（`core.execution`）

`core.execution` 將全系統之事件排空、執行期生命週期、跨進程全雙工 RPC、統一 `Task` 派發協調與每專案常駐守護進程收斂於五大單向無環子模組。

---

## 1. 內部拓撲與消費端 Port 邊界

```mermaid
flowchart TD
    D["daemon<br/>WorkspaceDaemon / SingleFlightDaemonSpawner / PeriodicTriggerLoop"] --> R["runtime<br/>RuntimeDispatcher / ResourceCoordinator / Tier1WorkerPool"]
    D --> L["lifecycle<br/>TurnEngine / ColdTurnRunner / WorkerContainerLifecycle"]
    D --> P["rpc<br/>MultiplexedChannel / PersistentRpcSession / RpcServerListener"]
    R --> L
    R --> P
    R --> E["event<br/>DoubleBufferedEventQueue / CausalLineage / TaskLocalOutbox"]
    L --> E
```

- **零反向依賴**：`runtime` 透過 `rpc` 唯讀探測線上 Daemon，並經外層注入之 `DaemonSpawner` 協定背景拉起，內部零匯入 `execution.daemon`。
- **消費端擁有 Port**：`ModuleProviderPort`、`ConfigViewPort`、`VfsEchoGuardPort` 與 `DaemonSpawner` 均定義於 `core.execution.runtime`，由 `core.surface.bootstrap` 負責轉接實作。
- **內部模組切分**：
  - `rpc`：`wire.py`（訊框編解碼、PID 探測與端點讀寫）、`channel.py`（`MultiplexedChannel` 狀態機）、`session.py`（交握、`PersistentRpcSession` 與 `RpcServerListener`）。
  - `runtime`：`module_loader.py`（`ProtectedModuleLoader` 與 scoped finder）、`step_context.py`（`StepTaskContext`）、`module_slot.py`（`LocalModuleSlotRegistry`）、`worker_handle.py`（`ActiveWorkerHandle` 與呼叫包裝）、`worker_spawn.py`（`--boot-file` 子進程啟動交握）、`worker_health.py`（`GroupMemoryHealthMonitor`）、`worker_pool.py`（`HotWorkerPool` / `OneShotVenvHost`）。
  - `daemon`：`contracts.py`（`CONTROL_*` 契約與狀態快照）、`scheduler.py`（`IdleTtlMonitor` / `PeriodicTriggerLoop`）、`watch_helpers.py`（核心樹掃描與防抖累積器）、`service.py`（`WorkspaceDaemon` 監督迴圈）。

---

## 2. 強型別雙緩衝事件引擎（`core.execution.event`）

`event` 為純資料緩衝與因果拓撲層（不載入業務模組、不持有跨 `.venv` 回呼指標），由主控端統一驅動批次折疊與前置過濾。

### 2.1 `EventOrdering` 批次折疊規則

| 模式 | 語意定位 | `DoubleBufferedEventQueue.freeze_and_swap` 行為 | 典型事件 |
| :--- | :--- | :--- | :--- |
| `EventOrdering.UNORDERED`（預設） | 狀態變更通知，訂閱者僅關心變更集合 | 以同 `EventId` 於該批**首次出現槽位**為錨點，保序合併 `raw_payload` 與逐筆 `record_lineages` 為單一 `EventBatchEnvelope`，同輪對每個命中訂閱者僅派發 1 次 | `core.space_updated`、`core.config_changed`、`core.workspace_reloaded` |
| `EventOrdering.ORDERED` | 時序敏感操作序列，不可合併去重 | 每顆事件封裝為單元素 `EventBatchEnvelope`，維持嚴格 FIFO 派發順序 | `core.module_removing` |

### 2.2 雙發射原語、靜態前置過濾與因果閉環偵測

1. **`emit`（預設延遲入列）vs `emit_imm`（單顆立即同步）**：
   - 系統不提供強制排空他人暫存事件之全域 `flush` 原語。
   - 每個單步持有 `TaskLocalOutbox`，固定綁定入站不可變 `base_lineage` 與正規化 `workspace_scope`。`TaskLocalOutbox.stage` 每次皆自 `base_lineage` 平行分支呼叫 `CausalLineage.advance`，確保同單步連發多顆同 `EventId` 不誤報自環；僅於單步成功返回後經 `drain_committed` 提交至 `TurnScope`，異常或取消時 `discard`。
   - `emit_imm` 透過 `compute_immediate_lineage` 立即同步派發目標訂閱者，絕不提前沖刷同單步或他步之待排空佇列。
2. **主控端靜態前置過濾（`EventBatchEnvelope.filter_for_subscription`）**：
   - 訂閱端可宣告純資料 `payload_filter`；主控端於請求 `resource_key` 鎖與進入 Worker 前先行過濾，並僅對命中紀錄呼叫 `CausalLineage.merge`，避免無關事件誤觸發 `PREEMPT` 或污染因果鏈。
3. **工作區範圍因果閉環偵測（`CausalLineage` / `ScopedHop`）**：
   - `CausalLineage` 隨事件封套與 `CallPropagationContext` 全程傳遞；跨子工作區同 `EventId` 因 `workspace_scope` 互異而合法放行，空字串 `""` 代表全域萬用範圍並與任何具名工作區衝突。
   - 一旦 `hop_conflicts` 偵測到 `(workspace_scope, EventId)` 閉環，第 1 次閉環立即拋出致命 `EventCycleError` 並中止整個 Turn；一般業務訂閱異常僅記錄於 `TurnScope` 診斷並隔離，不影響同輪其餘訂閱者。
4. **安全禁令**：`SecurityTier.GATED`、`SecurityTier.CRITICAL` 與 `DispatchMode.COLD_ONLY` 任務禁止掛載事件訂閱或定時排程。

---

## 3. 三大執行期生命週期與 Turn 狀態機（`core.execution.lifecycle`）

無論單次 Turn 跨派多少個 Tier 1 `.venv` 子進程，完整 Turn 狀態機（`TurnScope` 與 `DoubleBufferedEventQueue`）均由發起方主控端唯一持有，子進程僅執行單步並回傳已提交事件紀錄。

| 生命週期體系 | 核心類別 | 涵蓋階段 | 適用場景與收尾行為 |
| :--- | :--- | :--- | :--- |
| **冷派發完整回合** | `ColdTurnRunner` | Steps 1～6 | 無 Daemon 或 `COLD_ONLY` 任務；持 `installer.lock` 共享讀鎖（突變任務為獨佔寫鎖），結尾於 `finally` 執行 `LifoResourceStack.close_all_lifo` 完整卸載 |
| **熱派發單次請求** | `TurnEngine` | Steps 2～5 | 常駐容器承接前景 `TurnKind.HOT_FOREGROUND` 或背景 `TurnKind.HOT_BACKGROUND`；複用常駐底座，僅回收單次 `TurnScope.scoped_stack` |
| **常駐容器生命週期** | `WorkerContainerLifecycle` | 全程狀態機 | `WorkspaceDaemon` 主控生命週期（狀態機採 `ContainerState`），支援預熱降級隔離、`quiesce` 讓位與 `resume` 恢復 |

```mermaid
stateDiagram-v2
    [*] --> UNINITIALIZED
    UNINITIALIZED --> BOOTING : 初始化底座
    BOOTING --> WARMING : warmup() 逐模組預熱
    WARMING --> READY : 單模組異常隔離至 degraded_modules
    READY --> QUIESCED : quiesce() 讓位釋鎖
    QUIESCED --> READY : resume() 重載恢復
    READY --> DRAINING : drain_and_stop()
    QUIESCED --> DRAINING : drain_and_stop()
    DRAINING --> STOPPED : LifoResourceStack.close_all_lifo()
    STOPPED --> [*]
```

- **異常與中斷確定性規則**：
  - `WARMING` 階段單一擴充模組預熱失敗僅寫入 `degraded_modules`，容器仍正常進入 `READY`。
  - Step 2 主任務失敗時丟棄自身未提交事件，但若子任務已提交事件且非呼叫端主動取消，仍排空已提交子事件維持一致性。
  - Step 3～5 單一訂閱者遭 `PREEMPT` 僅標記 `preempted=True` 不記為錯誤；致命錯誤（`fatal_abort_turn=True`，如 `EventCycleError`）或 `cancel_token` 取消則立即清空殘餘佇列中止 Turn。
  - Step 6 LIFO 釋放中單一 `close()` 異常隔離為 `ErrorCode.TEARDOWN_ERROR` 寫入 `teardown_diagnostics`，強制繼續釋放其餘底層資源與檔案鎖。

---

## 4. 全雙工多工 RPC 通道（`core.execution.rpc`）

`Client <-> Daemon`、`Daemon <-> Tier 1 Worker` 與 `ColdTurn <-> OneShotVenvHost` 100% 共用同一套純標準庫迴路 Socket 協議（`127.0.0.1:0`，Windows 啟用 `SO_EXCLUSIVEADDRUSE`，免疫 `HTTP_PROXY`）。

- **訊框封裝與上限**：`[4-byte uint32 BE payload_len] + [UTF-8 JSON]`，雙端強制 `MAX_FRAME_BYTES = 64 MiB`，超限拒絕寫入並回報 `ErrorCode.PAYLOAD_TOO_LARGE`；拒絕 `NaN`/`Infinity` 與孤立 UTF-16 代理字元。
- **帶外標頭隔離與無飢餓重入**：傳輸控制中繼資料（`req_id`、`rejected_before_accept`、傳輸錯誤碼）置於 `RpcFrame.meta`，與業務負載 `RpcFrame.payload` 物理隔離；發起端分配奇數 `stream_id`、接受端分配偶數 `stream_id`，亂序完成零 Head-of-Line 阻塞，入站重入採按需執行緒避免多層反向呼叫死鎖。
- **Ack-Before-Side-Effects 鐵律**：`InboundCallHandler.on_call` 必須在任何業務副作用前呼叫 `ack_accepted()` 送出 `CALL_ACCEPTED`。`MultiplexedChannel.call` 統一回傳 `RemoteCallOutcome`：`RemoteCallOutcome.was_accepted == False` 可安全重連或冷降級；`True` 後斷線恆回報 `ErrorCode.TRANSPORT_LOST`，嚴禁自動重跑非冪等任務。
- **唯讀端點探測與持久自癒**：`probe_daemon_endpoint` 以無跟隨符號連結讀取 `.cache/daemon/daemon.json`（權限 `0o600`）並以常數時間 `hmac.compare_digest` 驗證 `auth_token`、`boot_id` 與 `workspace_root`，**嚴禁客戶端修改或刪除 `daemon.json`**；`PersistentRpcSession` 與 `call_ephemeral_daemon_rpc` 於 `was_accepted=False` 時依預算透明重連。

| `FrameKind` 群組 | `stream_id` | 方向與職責 |
| :--- | :---: | :--- |
| `HELLO` / `HELLO_ACK` | `0` | 常數時間驗證 `auth_token`、`boot_id` 與 `workspace_root` |
| `CALL_START` / `CALL_ACCEPTED` / `PROGRESS` / `CANCEL` / `CALL_RESULT` | `> 0` | 請求發起、收單確認屏障、有序進度回報、單流精準取消（含 `preempted` 標記）與結果終結 |
| `CONTROL_QUIESCE` / `CONTROL_RESUME` / `CONTROL_STATUS` / `CONTROL_RELOAD` / `CONTROL_STOP` / `CONTROL_ACK` | `0` | Daemon 控制面指令與 `meta.req_id` 配對確認（`CONTROL_REQUEST` 僅限內部 Worker 通道，外部 Daemon 控制面已拒收） |
| `PING` / `PONG` | `0` | 連線健康探針，不刷新 Daemon Idle TTL |

---

## 5. 統一派發與隔離執行中樞（`core.execution.runtime`）

`RuntimeDispatcher` 為全系統唯一 `Task` 派發、冷熱路由、資源並發與隔離執行協調點，統籌磁碟 `.modules/` 與無磁碟 `in_memory_modules` 雙軌執行。

### 5.1 核心模型、傳播上下文與服務注入
- **唯一執行單元**：所有能力均為 `Task` / `BoundTask`（附強型別 `TaskMetadata` 與 `TaskRouteSpec`），即便兩模組共置於同一 `venv_group`，跨模組呼叫 `ctx.call` 仍經主控端 `RuntimeDispatcher` 協調並執行無環 `call_stack` 檢查。
- **11 欄位顯式傳播（`CallPropagationContext`）**：涵蓋 `turn_id`、`call_tree_id`、`call_stack`、`lineage`、`is_internal_trigger`、`is_nested_call`、`in_event_chain`、`from_hot_container`、`hot_workspaces`、`cold_shared_workspaces` 與 `profile_mem`。
- **跨 Tier 對稱服務注入（`ModuleRuntimeServices`）**：透過 `DispatcherHostOptions.module_services_factory` 與 `WorkerBootstrapConfig.host_dir` 對稱注入 `ScopedVfs`、`StructuredLogger`（寫入 `.cache/logs/modules/<module>.jsonl`）、`LocaleCatalog`、`ConfigStore`、`ContributesAggregator` 與 `Profiler`；`TaskContext` 內建 `SpaceClient`（`ctx.spaces`，除單空間 `status`/`list_files`/`diff`/`scan`/`resolve_uri` 外，亦提供對稱保序批次方法 `status_many`/`list_files_many`/`diff_many`/`scan_many`/`resolve_uris`，分別對應 `core.space.{status,files,diff,scan}_batch` 與 `core.space.resolve_uris`，且 `list_files`/`list_files_many` 支援 `include_hashes=False` 免雜湊快路徑）、`resolve_uri` 與受管子進程 `run_process`。其中同工作區本地 Tier 0 呼叫 `core.space.files`（`tuple[SpaceFileEntry, ...]`）與 `core.space.files_batch`（`tuple[tuple[SpaceFileEntry, ...], ...]`）透過內部直通路徑略過重複 `DataclassCodec` 編解碼（完整保留 `QuiesceWait`、`Stage1Gates` 與呼叫者權限過濾；跨倉／Tier 1／CLI 維持 JSON 編碼）。
- **受控 TLS 承繼並行輔助（`RuntimeTlsSnapshot` / `run_parallel_with_inherited_tls`）**：`context_vars.py` 提供不可變五棧快照 `capture_runtime_tls_snapshot` 與 `inherited_runtime_tls_scope`；`step_host.py` 的 `run_parallel_with_inherited_tls` 以有界 `ThreadPoolExecutor` 同步回收執行緒、將父執行緒 TLS 承繼至工作執行緒，並於啟用 `ProfilerSession` 時為各軌道配置獨立子會話於匯合後合併子樹（未啟用剖析時零額外開銷）。
- **6 組強型別系統事件**：`SPACE_UPDATED_EVENT`、`SPACE_REGISTRY_CHANGED_EVENT`、`CONFIG_CHANGED_EVENT`、`MODULE_INSTALLED_EVENT`、`WORKSPACE_RELOADED_EVENT`（以上皆 `UNORDERED`）與 `MODULE_REMOVING_EVENT`（`ORDERED`）。

### 5.2 並發鎖定、安全邊界與全域 `QUIESCE` 屏障
- **三模式資源協調（`ResourceCoordinator`）**：以單檔 `FileLock` 與桶佇列統籌 `ConcurrencyMode.PARALLEL`、`ConcurrencyMode.SERIALIZE` 與 `ConcurrencyMode.PREEMPT`（前景優先搶佔背景）。同 `resource_key` 呼叫棧重入僅允許同進程 `SERIALIZE -> SERIALIZE`；任何涉及 `PREEMPT` 之同鍵重入立即拋出 `ErrorCode.ILLEGAL_LOCK_REENTRANCY`。
- **安全與跨工作區防線**：`SecurityTier.GATED` 與 `SecurityTier.CRITICAL` 強制驗證 `approval_scope`；`CRITICAL` 拒絕非頂層前景呼叫；跨工作區呼叫一律阻斷 `GATED` 並清空跨倉 `approval_scope`。
- **全域單一靜默屏障（`LifecycleReloadGate`）**：以單調遞增 `quiesce_epoch` 與單一租約門檻控管模組熱重載、停機排水與逾時自癒恢復；`QUIESCED` 期間外部 `HYBRID` 請求排隊等待 `RESUME`，`core.*` 與已受理重入鏈豁免。

### 5.3 Tier 0 / Tier 1 隔離載入與安全啟動交握
- **Tier 0 隔離與 `yscb.<mod>.sdk` 公開契約通道（`ProtectedModuleLoader`）**：採標準 `sys.meta_path`（`_ScopedModuleFinder`）與模組局部 `__builtins__["__import__"]` 隔離載入（零全域 `sys.path` 污染、零執行期直譯器 Monkey-Patching）。跨模組契約共享走 `yscb.<mod_pkg>.sdk`（`-` 正規化為 `_`），強制驗證 `ModuleDescriptor.direct_dependencies` 直接依賴 DAG 與無環檢查，並於熱重載時透過 `ProtectedModuleLoader.invalidate_module_sdk` 連動失效；`ProtectedModuleLoader.load_module_artifact` 優先呼叫 `create_module()`，缺席時自動偵測唯一具象 `Module` 子類。
- **Tier 1 子進程與 `--boot-file` 安全交握（`Tier1WorkerPool` / `worker_entry.py`）**：
  - 主控端於快取目錄內以 `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW`（`0o600`，Windows 略過 `O_NOFOLLOW`）獨佔建立 `.wboot_<boot_id>.json` 傳遞 `WorkerBootstrapConfig`，以 `--boot-file=<path>` 啟動子進程（`stdin=DEVNULL`）；單次驗證密鑰僅經 `_YSCB_WORKER_AUTH_TOKEN` 環境變數傳遞並於子進程首步彈出清除，啟動檔於雙端 `finally` 立即刪除。
  - 共置 `venv_group` 預熱崩潰時逐一隔離毒丸模組為 `ErrorCode.WORKER_CRASHED` 並重啟健康同儕；支援 `Tier1WorkerPool.sweep_idle_worker_memory` 定期回收膨脹之空閒 Worker。

---

## 6. 每專案常駐守護進程（`core.execution.daemon`）

`WorkspaceDaemon` 為極薄進程外殼（狀態機採 `ContainerState`），100% 委派同一 `RuntimeDispatcher` 並以單一條件變數 `_cond` 驅動事件監督迴圈。

### 6.1 雙鎖防啟動風暴與 Idle TTL 契約
- **鎖職責分離**：`.cache/daemon/daemon.lock` 僅由 Daemon 進程自身獨佔持有（持有者為唯一有權寫入 `0o600` 與刪除 `.cache/daemon/daemon.json` 之進程）；外部並發冷啟動拉起則競爭 `.cache/daemon/spawn.lock` + `spawn_lease.json`（`SingleFlightDaemonSpawner`），並透過 `.cache/daemon/spawn_probe.json`（按 `hostname|platform` 分鍵、`REAP_THRESHOLD = 2`）偵測遭沙盒靜默回收之環境自動停用 `auto_spawn`（`YSCB_FORCE_DAEMON=1` 可覆寫）。
- **原子 Idle TTL 與長週期豁免**：僅外部前景業務呼叫與非免回音之真實外部檔案／組態變動會呼叫 `IdleTtlMonitor.record_external_activity` 續命；`CONTROL_STATUS`、`PING`、背景輪詢與空閒長連線絕不續命亦不阻擋休眠。若 `PeriodicTriggerLoop.has_long_period_task` 偵測到已啟用且 `interval > idle_ttl_sec` 之長週期任務，則自動豁免 Idle TTL（`DaemonStatusSnapshot.idle_ttl_remaining_sec = None`）。

### 6.2 四大背景觸發源與 `core` 異動安全停機
1. **空間變更監視**：`WARMING` 前即啟動 `PollingDirectoryWatcher` 建立初始基線（預設輪詢 `1.0s`，活躍前景呼叫期間讓步並設 `5.0s` 防飢餓上限），首次 `READY` 觸發一次 `startup_catchup=True`。
2. **單趟去重重載與 30s 記憶體巡檢**：在共享 `installer.lock` 內先重同步監視基線再單趟完成模組／組態重載；`READY` 且未靜默時每 `30s` 鎖外呼叫 `sweep_idle_worker_memory`（絕不續命 Idle TTL）。
3. **定時排程（`PeriodicTriggerLoop`）**：依 `enabled_config_key` 動態啟停、嚴格 `fixed-delay` 防重疊堆積，完成時間原子落盤至 `.cache/daemon/periodic_state.json`，並透過記憶體快取之 `PeriodicTriggerLoop.snapshot_schedules` 提供零磁碟 I/O 排程倒數快照。
4. **前景脫鉤背景訂閱（`background_only=True`）與 `core` 異動安全退出**：前景命中 `background_only=True` 訂閱者時入列單飛背景執行緒以獨立 `HOT_BACKGROUND` Turn 執行；`WorkspaceDaemon` 於 `__init__` 擷取純記憶體 `.modules/core` SHA-256 基線，若偵測 `core` 異動則**安全排空 `DRAINING` -> 關閉監聽並刪除 `daemon.json` -> 釋放 `daemon.lock` 乾淨退出**，交由下次呼叫 `auto_spawn` 拉起新版。

### 6.3 `CONTROL_*` 控制訊框回應契約

| 控制幀 | 請求負載 | 核心回應與行為 |
| :--- | :--- | :--- |
| `CONTROL_STATUS` | 無 | `{"ok": True, "status": <DaemonStatusSnapshot>}`（含主進程 `daemon_rss_mb`、涵蓋 RPC 與內部背景任務之 `in_flight_tasks` 與截斷前 `total_in_flight_tasks`、`active_background_turns`、`queued_background_events`、`periodic_schedules`、最近 16 筆背景錯誤與 `profiler_summary`，不續命 TTL） |
| `CONTROL_QUIESCE` | `DaemonQuiesceControl(lease_sec, drain_timeout_sec)` | 成功進入全域靜默回傳 `state`、`epoch` 與 `teardown_diagnostics`；排水逾時回 `error="daemon_busy"` |
| `CONTROL_RESUME` | `DaemonResumeControl(expected_epoch)` | 回傳 `state`、`reloaded`、`restart_required` 與 `teardown_diagnostics`（若 `installer.lock` 忙則排入監督迴圈延遲恢復） |
| `CONTROL_RELOAD` | `DaemonReloadControl(modules)` | 熱重載指定或全部模組；預熱／靜默期回 `deferred=True`；若 `core` 異動回 `restart_required=True` 並排空退出 |
| `CONTROL_STOP` | `DaemonStopControl(force)` | 不可逆鎖存終止、排空並回報 `teardown_diagnostics` |
| `CONTROL_REQUEST` | （已退役） | 外部控制面一律回傳 `{"ok": False, "error": "codec_validation_failed", ...}` |
