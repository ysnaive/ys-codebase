# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Wave 5 (L4 `execution` 22 檔) 四層繁中意圖標註與確定性內部收斂 (sub_05)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依主計畫拓樸順序推進 Wave 5 (L4 `execution` 22 檔)：`event/*`、`lifecycle/*`、`rpc/*`、`runtime/*`、`daemon/*` 全數檔案之 Agent-First 四層繁體中文無歧義標註，並依使用者全域指令直接完成確定性內部收斂與子計畫結案。
- **核心目標**：
  1. **Step 1（已完成）**：完成 `core_v2/source/core/core/execution/` 旗下 22 個 `.py` 檔案（`22` 份模組級 Docstring + `1,194` 個類別／函式／方法符號 = **`1,216` 個符號 100% 覆蓋**，Step 1 標註行數 `20,772 -> 21,909` LOC）之四層繁體中文無歧義意圖標註，經 `strip_docstrings` AST 比對驗證 **100% 執行語意等價**，且 `Gate 0` 禁用詞彙正則 **0 命中**。
  2. **Step 2 & Step 3（已完成）**：在 100% 保留公開 `__all__` 與五大活規格（`event.md`、`lifecycle.md`、`rpc.md`、`runtime.md`、`daemon.md`）前提下，執行 `EXE-01`～`EXE-06` 確定性內部瘦身（`21,909 -> 21,896` LOC），並完整整理 `EXE-C01`～`EXE-C05` 契約級候選供開發者後續統一審閱。
- **既有組件復用與查重 (Reuse Discovery)**：對齊 `sub_module_design/execution/*.md` 及 `tests/test_gate0.py` 單向匯入白名單、禁止跨類別私有存取、槽位屬性完整性檢查與禁止可變類別屬性。
- **邊界排除 (Explicitly Excluded)**：保留所有公開門面與活規格不變；嚴禁改動多鎖階層順序、雙緩衝事件因果鏈、奇偶串流多工 RPC 握手與 Tier 0/Tier 1 沙盒隔離防線。
- **架構影響範圍**：`core_v2/source/core/core/execution/{__init__.py, event/*, lifecycle/*, rpc/*, runtime/*, daemon/*}` 共 22 檔。

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] Step 1 四層繁體中文無歧義標註驗收結果**：
  - 涵蓋 `execution` 全 22 檔、`1,216/1,216` 個模組／類別／函式符號 100% 繁中標註覆蓋，通過 AST `strip_docstrings` 等價性與 `Gate 0` 審查。
- **[P00:DR-02] Step 2/3 確定性內部收斂與契約級候選分流**：

### A. `【內部瘦身】` 已執行項目（`EXE-01`～`EXE-06`：100% 保留公開 API 與五大活規格）

| 編號 | 檔案與位置 | 目標符號 | 冗餘根因與收斂實作 |
| :--- | :--- | :--- | :--- |
| `EXE-01` | `event/engine.py` | `_merge_wildcard_hop` / `_merge_single_scoped_hop` | 單一呼叫點萬用跳點折疊拆成雙函式；內聯合併至 `_merge_single_scoped_hop` 並以生成器短路判定既有覆蓋。 |
| `EXE-02` | `lifecycle/engine.py` | `WorkerContainerLifecycle.{get_degraded, get_runtime_degraded, has_index_degraded}` | 三處重複手寫 `isinstance(module_id, ModuleId)` 拋錯樣板；抽為靜態守衛 `_require_mod_id`。 |
| `EXE-03` | `runtime/contracts.py` | `_FrozenJsonMapping` / `_FrozenEnvMapping` | 兩組唯讀映射包裝類別完全重複實作 `__getitem__`、`__iter__`、`__len__`、`__repr__`；抽取 `@dataclass(frozen=True, slots=True)` 泛型基底 `_FrozenMappingBase`，同時保留兩具體子類別供 `isinstance` 快篩區分。 |
| `EXE-04` | `runtime/services.py` | `_NullStructuredLogger` / `_RotatorStructuredLogger` | 兩組日誌器重複實作名稱驗證、`LogLevel`/純字串/JSON 欄位校驗及 `debug`/`info`/`warning`/`error` 四級便捷方法；抽取抽象基底 `_StructuredLoggerBase` 共用。 |
| `EXE-05` | `runtime/worker_pool.py` | `HotWorkerPool._notify_env_touch_used` / `OneShotVenvHost._notify_env_touch_used` | 熱池與冷宿主重複實作相同之 `invoke_observer_safely` 環境時戳更新邏輯；抽取模組級 `_notify_handle_env_touched` 共用。 |
| `EXE-06` | `runtime/dispatcher.py` | `_collect_dispatched_task_names` | 手寫迴圈加尾端空串列／插入分支繁瑣；以 `dict.fromkeys` 保序去重並前置補齊主任務名。 |

### B. `【契約級調整】` 保留門面待開發者拍板項目（`EXE-C01`～`EXE-C05`）

| 編號 | 檔案與目標符號 | 跨領域引用統計 | 現況說明與後續門面整併建議 |
| :--- | :--- | :---: | :--- |
| `EXE-C01` | `event/engine.py`：`hop_conflicts`、`RawEventRecord`、`BoundEventSubscription`、`TaskLocalOutbox`、`DoubleBufferedEventQueue` | `ext=0` | 上層 `surface` 僅消費 `EventMetadata`、`EventOrdering`、`EventSubscriptionSpec`、`CausalLineage`；佇列與暫存匣屬執行引擎內部機制，後續可評估與公開 SDK 事件契約分層。 |
| `EXE-C02` | `lifecycle/engine.py`：`TurnKind`、`TaskStepExecutor`、`TurnEngine`、`ColdTurnRunner` | `ext=0` | 僅由 `execution.runtime` 組裝與驅動，外部領域僅讀取 `ContainerState`、`LifoResourceStack`、`TurnExecutionReport`；後續可評估標註為執行域內部協定。 |
| `EXE-C03` | `rpc/channel.py`：`RpcEndpointInfo`、`RpcFrame`、`RemoteCallOutcome`、`InboundCallHandler`、`bind_loopback_ephemeral`、`MultiplexedChannel`、`accept_worker_handshake`、`register_rpc_host_surface_guard` | `ext=0` | `surface` 僅使用 `PersistentRpcSession`、`call_ephemeral_daemon_rpc`、`query_daemon_control`、`probe_daemon_endpoint`、`wait_for_handoff_daemon_endpoint`；底層幀與握手原語僅供 `runtime`/`daemon` 使用。 |
| `EXE-C04` | `runtime/{wire,route_index,turn_session,step_host,gates,coordinator,module_slot,worker_entry,worker_pool}.py` 多項重匯出符號 | `ext=0` | 因 `runtime/__init__.py` 同時承擔對 `daemon`/`surface` 之門面與子模組彙整，部分僅同套件跨檔協作之內部類別亦列於 `runtime.md`；已 100% 保留，後續可區分外部宿主契約與 `runtime` 內部組件。 |
| `EXE-C05` | `daemon/service.py`：`DaemonStatusSnapshot`、`IdleTtlMonitor`、`PeriodicTriggerLoop` | `ext=0` | `bootstrap` 僅組裝 `WorkspaceDaemon`、`SingleFlightDaemonSpawner`、`DaemonWatcherConfig` 與控制訊框 DTO；內部計時與排程迴圈可評估收斂為私有元件或維持可測試組件。 |

### C. `【必留保命】` 關鍵安全與並發防線（嚴禁誤刪）
- **多層鎖階層與退鎖回呼**：`ResourceCoordinator`（`_map_lock -> bucket.cond -> FileLock` 且延後釋鎖防 Windows 句柄競態）、`LifecycleReloadGate`（`_op_lock -> _cond` 鎖外通知）、`RuntimeDispatcher`（依記憶體位址固定雙倉鎖序）、`WorkspaceDaemon`（`_space_watcher_lock` 與主 `_cond` 分離，交棒前先釋放 daemon 鎖）。
- **Tier 0 命名空間匯入守門與執行緒繼承鉤子**：`module_slot.py` 之 `_ScopedModuleFinder`、`_WorkerHostGuardState` 與執行緒衍生安全快照繼承，阻擋業務模組偷渡控制面 API 或跨模組私有空間。
- **Tier 1 毒丸崩潰隔離與 TAINTED 淘汰**：`worker_pool.py` 於預熱崩潰時逐模組隔離 `WORKER_CRASHED` 並重啟同儕；逾時或取消單步立即標記句柄 `TAINTED` 排空強殺，絕不重用受污染子進程。
- **`Gate 0` 惰性持有器與弱引用橋接**：`_ActiveServicesHolder`、`_WorkerHostGuardState`、`_ScopedFinderState`、`_GateShutdownInternals`、`_SlotRegistryInternals`、`_RpcHostSurfaceGuard` 全數屬 `Gate 0` 不可變類別屬性與禁跨類存取 `_private` 之必留合規架構。

## 3. 開放議題與確認紀錄

- 依使用者全域授權指令（確定性直接收斂、非確定性保留公開門面並記錄候選），本子計畫所有執行決策均已確認完畢，狀態標記為 `Confirmed`。
