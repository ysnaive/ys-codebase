# 專題調研與分析報告：Core 執行域（core/execution）Mode A 程式碼與測試全量審計 (R04)

> **調研主題**：YS-Codebase 2.0 `core/execution`（`daemon`、`runtime`、`lifecycle`、`event`、`rpc`）Mode A 靜態程式碼審計與測試套件整併評估（Shard R04）  
> **建立日期**：2027-01-02  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：
  - `core/execution` 為 YS-Codebase 2.0 六大核心子域之 Domain 5（執行、RPC 與常駐調度域），承載跨平台 Socket 多工 RPC（`rpc`）、同步／延遲事件引擎（`event`）、LIFO 資源生命週期與 Turn 執行引擎（`lifecycle`）、五階段任務派發與 Tier-0／Tier-1 Worker 隔離池（`runtime`），以及工作區常駐守護進程（`daemon`）。
  - 本分片（Shard R04）執行全倉唯讀 **Mode A（演進收斂模式，允許破壞性清理死碼、相容別名與冗餘轉發殼層）** 之 `/code-audit`（`D1`–`D5` 五維診斷與 `S1`–`S6` 無損重構律）與 `/test-audit`（`T-01`–`T-06` 六大測試異味與 1:1 檔案／方法級整併映射），目標為在不破壞高內聚並行狀態機與公開 SDK 契約的前提下，全面盤點可收斂之契約瑕疵、歷史殘留分支、跨檔重複骨架與人工拆檔測試技術債。
- **調研範疇與約束條件**：
  - **生產程式碼範疇（100% 逐檔覆蓋，共 36 個 `.py` 檔，22,068 物理行）**：`yscb/source/core/core/execution/` 全域（含根 `__init__.py`、`event/` 2 檔、`lifecycle/` 2 檔、`rpc/` 4 檔、`daemon/` 6 檔、`runtime/` 21 檔）。
  - **測試程式碼範疇（100% 逐檔覆蓋，共 3 個測試檔，6,859 物理行）**：`yscb/source/core/tests/test_execution_core.py`（846 行）、`yscb/source/core/tests/test_runtime_daemon_a.py`（2,252 行）、`yscb/source/core/tests/test_runtime_daemon_b.py`（3,761 行）。
  - **審計約束與紅線**：
    1. **唯讀紀律**：100% 唯讀靜態審計，不修改任何生產碼、測試碼、組態或 `plan.md`。
    2. **三不拆閘門（Three No-Split Gates）**：嚴格遵守 `CodeQualityStandards.md` §3 之 `S6` 反過度拆檔原則，禁止僅因行數（LOC）強行拆解共用同一組 `threading.Condition`／鎖定順序不變量之並行狀態機，亦禁止製造單行轉發殼層。
    3. **雙重驗證鐵律（Dual Verification）**：所有 `D2` 死碼刪除與 `` `[Mode A]` `` 介面收斂項，均已透過 `python yscb.py ast refs`（靜態符號圖）與 `python yscb.py ast grep`（全倉 685 檔字面掃描）雙重驗證，並核對 `core.surface.sdk` 與 `core.surface.sdk.advanced` 公開重匯出邊界。
    4. **威脅模型基線**：恪守 `Honest-but-Buggy` 本地受信任開發工具基線，不建議多租戶對抗式沙箱或底層黑魔法防禦。

### 1.1 受審檔案全量盤點表（36 生產檔 + 3 測試檔）

| 子域 / 分類 | 檔案路徑（相對於工作區根目錄） | 物理行數 | 核心職責與審計覆蓋狀態 |
| :--- | :--- | :---: | :--- |
| `execution` 根門面 | `yscb/source/core/core/execution/__init__.py` | 6 | 頂層子套件匯出門面（`daemon`, `event`, `lifecycle`, `rpc`, `runtime`）；100% 已審 |
| `execution.event` | `yscb/source/core/core/execution/event/__init__.py` | 34 | 事件引擎公開符號匯出門面；100% 已審 |
| `execution.event` | `yscb/source/core/core/execution/event/engine.py` | 503 | 拓撲排序、深度防環、`EventBatchEnvelope` 與訂閱過濾引擎；100% 已審 |
| `execution.lifecycle` | `yscb/source/core/core/execution/lifecycle/__init__.py` | 30 | 生命週期與 Turn 引擎匯出門面；100% 已審 |
| `execution.lifecycle` | `yscb/source/core/core/execution/lifecycle/engine.py` | 883 | `LifoResourceStack`、`WorkerContainerLifecycle`、`TurnEngine`；100% 已審 |
| `execution.rpc` | `yscb/source/core/core/execution/rpc/__init__.py` | 52 | RPC 傳輸層匯出門面；100% 已審 |
| `execution.rpc` | `yscb/source/core/core/execution/rpc/wire.py` | 620 | 4-byte 長度幀編解碼、Unix Socket / Loopback TCP 端點與 `daemon.json` 驗證；100% 已審 |
| `execution.rpc` | `yscb/source/core/core/execution/rpc/channel.py` | 1,094 | `MultiplexedChannel` 單連線雙向串流多工、流量上限與心跳狀態機；100% 已審 |
| `execution.rpc` | `yscb/source/core/core/execution/rpc/session.py` | 955 | `PersistentRpcSession`、`RpcServer` 與 `CALL_ACCEPTED` 失敗封閉重試語義；100% 已審 |
| `execution.daemon` | `yscb/source/core/core/execution/daemon/__init__.py` | 95 | PEP 562 延遲載入門面；100% 已審 |
| `execution.daemon` | `yscb/source/core/core/execution/daemon/contracts.py` | 309 | Daemon 組態、控制請求與 `DaemonStatusSnapshot` 唯讀 DTO；100% 已審 |
| `execution.daemon` | `yscb/source/core/core/execution/daemon/scheduler.py` | 424 | `PeriodicTriggerLoop` 週期排程、單調時鐘防回撥與原子狀態持久化；100% 已審 |
| `execution.daemon` | `yscb/source/core/core/execution/daemon/spawn_probe.py` | 324 | `SingleFlightDaemonSpawner` 跨進程單飛孵化鎖與風暴抑制探針；100% 已審 |
| `execution.daemon` | `yscb/source/core/core/execution/daemon/watch_helpers.py` | 381 | 核心樹狀簽章掃描、模組監看路徑解析與閒置 Worker RSS 巡檢器；100% 已審 |
| `execution.daemon` | `yscb/source/core/core/execution/daemon/service.py` | 1,944 | `WorkspaceDaemon` 主狀態機、RPC 控制面與背景監看協調；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/__init__.py` | 388 | Runtime 子域匯出門面（含 `cli_contracts` 輕量直連與 PEP 562 延遲屬性）；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/cli_contracts.py` | 511 | 零 VFS／Space 依賴之熱路徑契約（`TaskMetadata`、`SecurityTier`、`DispatchMode` 等）；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/context_vars.py` | 281 | Step 執行期 `ContextVar` 傳播與呼叫端環境變數白名單清洗；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/contracts.py` | 1,580 | `TaskContext`、`SpaceClient`、`YscbModule`、內建系統事件與執行期 DTO；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/coordinator.py` | 704 | `ResourceCoordinator`（`SERIALIZE`/`PREEMPT`、同棧重入與跨進程檔案鎖）及 `SharedCancelGroup`；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/daemon_wire.py` | 303 | Daemon RPC 呼叫封包與 `CallPropagationContext` 11 欄位線性編解碼；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/dispatcher.py` | 2,369 | `RuntimeDispatcher` 五階段派發管線、熱／冷路由與跨進程重入協調；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/gates.py` | 1,116 | 安全層級閘門、`LifecycleReloadGate`（`QUIESCE` 屏障）與 `ColdInstallerLockManager`；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/module_loader.py` | 982 | `ProtectedModuleLoader` 套件隔離載入、Public SDK 虛擬命名空間與跨模組私有匯入攔截；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/module_slot.py` | 959 | `LocalModuleSlotRegistry` Tier-0 模組單例生命週期槽位與 ABA 防護；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/route_index.py` | 354 | 任務與事件訂閱路由表建置及 `periodic` 排程規格索引；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/services.py` | 1,294 | 模組級 VFS 權限收斂、`ConfigStore`、結構化 Logger 與 `FlightLogRouter` 工廠；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/step_context.py` | 532 | 具體 `TaskContext` 建構、`run_process` 進程樹託管與 LIFO 資源綁定；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/step_host.py` | 803 | `StepExecutionHost` Tier-0 本地執行與 Tier-1 遠端 Worker 步驟派發；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/turn_session.py` | 667 | `ActiveTurnSession`、`TurnSessionRegistry` 與延遲背景事件合併佇列；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/wire.py` | 229 | Worker 子進程命令／回呼控制封包與環境指紋計算；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/worker_entry.py` | 670 | Tier-1 Worker 子進程入口、反向 RPC 通道與 `yscb.*` 匯入阻斷防衛；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/worker_handle.py` | 661 | `ActiveWorkerHandle` 雙向通道綁定、Windows PID 解析與優雅停機序列；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/worker_health.py` | 176 | `GroupMemoryHealthMonitor` 群組 RSS 基準線 EMA 與水位線判定純邏輯；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/worker_pool.py` | 1,400 | `HotWorkerPool` 常駐池租借／預熱／淘汰狀態機與 `OneShotVenvHost`；100% 已審 |
| `execution.runtime` | `yscb/source/core/core/execution/runtime/worker_spawn.py` | 509 | `0o600` `.wboot_*.json` 啟動檔寫入、進程孵化與反向握手等待；100% 已審 |
| `core/tests` | `yscb/source/core/tests/test_execution_core.py` | 846 | `event`、`lifecycle`、`rpc` 與部分 `runtime`/`daemon` 邏輯單元測試（9 個測試方法）；100% 已審 |
| `core/tests` | `yscb/source/core/tests/test_runtime_daemon_a.py` | 2,252 | Runtime／Daemon 混合整合與單元測試 Part A（13 個 `@e2e_test` 方法）；100% 已審 |
| `core/tests` | `yscb/source/core/tests/test_runtime_daemon_b.py` | 3,761 | Runtime／Daemon 混合整合與單元測試 Part B（15 個 `@e2e_test` 方法）；100% 已審 |

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 子系統拓撲、公開契約邊界與「三不拆」反詰驗證

1. **域內單向 DAG 與分層不變量驗證（`Pass`，`0` 處循環或越層依賴）**：
   - 全量掃描 36 個生產檔之靜態與頂層 `import`，確認嚴格符合單向無環拓撲：
     - `daemon` → `runtime`, `rpc`, `lifecycle`（`runtime` 零反向匯入 `daemon`；`RuntimeDispatcher` 僅依賴 `runtime/contracts.py:L1443` 定義之 `DaemonSpawner` Protocol）。
     - `runtime` → `lifecycle`, `event`, `rpc`（零向上匯入 `core.surface`）。
     - `lifecycle` → `event`（透過 `lifecycle/engine.py:L271` 之 `TaskStepExecutor` 介面反轉解耦，不依賴 `runtime`）。
     - `event` → `foundation`；`rpc` → `foundation`, `filesystem.fs`。
   - 全域生產碼 **零處函式內延遲循環匯入**，亦 **零處 `TODO`/`FIXME`/`HACK`/單號註解或 `_compat`/`deprecated` 相容殼層**。
2. **公開 SDK 契約邊界盤點（不可於域內單獨刪除之公開符號）**：
   - `core.surface.sdk` 直接重匯出 21 個 `core.execution` 符號：`EventMetadata`、`CONFIG_CHANGED_EVENT`、`MODULE_INSTALLED_EVENT`、`MODULE_REMOVING_EVENT`、`SPACE_REGISTRY_CHANGED_EVENT`、`SPACE_UPDATED_EVENT`、`WORKSPACE_RELOADED_EVENT`、`ConcurrencyMode`、`ConfigChangedEventPayload`、`DispatchMode`、`Empty`、`ExitCodeProvider`、`HumanRenderable`、`ModuleLifecycleEventPayload`、`ProcessResult`、`SecurityTier`、`SpaceClient`、`SpaceUpdatedEventPayload`、`TaskContext`、`TaskOutcome`、`TaskRef`。
   - `core.surface.sdk.advanced` 重匯出 11 個符號：`CONFIG_CHANGED_EVENT_ID`、`MODULE_INSTALLED_EVENT_ID`、`MODULE_REMOVING_EVENT_ID`、`SPACE_REGISTRY_CHANGED_EVENT_ID`、`SPACE_UPDATED_EVENT_ID`、`WORKSPACE_RELOADED_EVENT_ID`、`ClientRoutingPolicy`、`ExecutionPriority`、`TaskMetadata`、`YscbModule`、`format_output`。
3. **「三不拆閘門」與疑似重複項之反向證偽（Falsification）**：
   - **高內聚並行狀態機不強拆（`S6` Gate 1）**：`WorkspaceDaemon`（`daemon/service.py`，1,944L）、`RuntimeDispatcher`（`runtime/dispatcher.py`，2,369L）、`MultiplexedChannel`（`rpc/channel.py`，1,094L）、`HotWorkerPool`（`runtime/worker_pool.py`，1,400L）、`LocalModuleSlotRegistry`（`runtime/module_slot.py`，959L）與 `LifecycleReloadGate`（`runtime/gates.py`，1,116L）先前已完成正交職責外提（`scheduler`、`spawn_probe`、`watch_helpers`、`step_host`、`turn_session`、`route_index`、`worker_handle`、`worker_health`、`worker_spawn`、`module_loader`、`step_context`）。現存主體各自圍繞單一 `threading.Condition` 或雙層鎖序不變量（如 `ColdInstallerLockManager` 之 `_op_lock -> _cond`、`MultiplexedChannel` 之 `_state_cond` 與 `_write_lock`）運作；若再按行數硬拆，必將跨檔暴露私有鎖狀態並製造轉發膠水，故判定為健康內聚，**嚴禁按 LOC 強拆**。
   - **`rpc/wire.py:L59-100`（`is_daemon_pid_alive`）對比 `core/foundation/proc.py`（`is_process_alive`）之證偽**：`rpc/wire.py` 位於 CLI 熱啟動超快路徑（`fast_session.py -> call_ephemeral_daemon_rpc`），刻意避免匯入重達 1,909 行且頂層載入 `subprocess` 與 Win32 JobObject／Darwin `libproc` `ctypes` 結構之 `proc.py`。此分流具備明確冷啟動延遲依據，非盲目複製（惟若未來拆分 `foundation` 輕量無 `subprocess` 探針葉模組，可再統一 Darwin 殭屍進程 `pbi_status == 5` 判定）。

### 2.2 五維度靜態診斷總表 (D1-D5 & S1-S6)

全域生產碼共檢出 **`` `[P0]` `` 0 項、`` `[P1]` `` 8 項、`` `[P2]` `` 3 項**（無資源洩漏、無鎖序死結、無吞錯、無正交軸沾黏）：

| 編號 | 檔案與行號 | 維度 | 嚴重度 | 異味證據與根因剖析 | 對應重構律處方 |
| :---: | :--- | :---: | :---: | :--- | :--- |
| `P1-01` | `yscb/source/core/core/execution/rpc/session.py:L224-235`、`yscb/source/core/core/execution/runtime/worker_entry.py:L641-648` | `D4` 契約語義瑕疵 | `` `[P1]` `` | `_connect_and_handshake_socket` 在客戶端 `HELLO` 幀傳送 `"peer_pid": endpoint.pid`，惟 `RpcEndpointInfo.pid` 語義為**目標監聽伺服器 PID**（如 `daemon.json` 內之 Daemon PID），導致所有連入 `WorkspaceDaemon` 之 CLI／SDK 客戶端均將 Daemon 自身 PID 誤報為 `peer_pid`；同時迫使 `worker_entry.py:L641` 將 Worker 自身 `os.getpid()` 塞入目標伺服器 `RpcEndpointInfo.pid` 欄位，方能使 Windows 下 `ActiveWorkerHandle.effective_pid` 運作。 | `S5`：於 `rpc/session.py:L230` 改傳 `"peer_pid": os.getpid()`，使 `HELLO.peer_pid` 真實反映發起端進程 PID，並還原 `RpcEndpointInfo.pid` 為純目標端點描述。 |
| `P1-02` | `yscb/source/core/core/execution/runtime/worker_entry.py:L615-620` | `D2` 歷史殘留分支 | `` `[P1]` `` | `worker_main` 仍保留 `elif eff_argv[1] == "--stdin":`（由 `stdin` 讀入 JSON）與 `else: raw_text = eff_argv[1]`（直接由命令列參數讀入原始 JSON，違反 `DN-09` 避免進程命令列暴露啟動元資料之設計）兩條舊版啟動分支；全倉唯一孵化端 `worker_spawn.py:L440` 已 100% 採用 `--boot-file=`（`0o600` `.wboot_*.json`）。 | `S6`（`` `[Mode A]` ``）：刪除 `--stdin` 與裸 `argv[1]` JSON 兩條死分支；非 `--boot-file=` 開頭時直接失敗封閉回傳退出碼 `2`。 |
| `P1-03` | `rpc/session.py:L356-368, L567`、`runtime/gates.py:L250, L270-288, L313`、`runtime/dispatcher.py:L1243-1245`、`runtime/coordinator.py:L139-142, L199, L589-599`、`runtime/module_slot.py:L165-173, L656-661` | `D2` 零引用死碼與冗餘鎖讀取 | `` `[P1]` `` | 雙重驗證確認 7 組零引用方法／唯寫欄位／廢棄參數：(1) `PersistentRpcSession.is_connected`、`channel_generation` 與唯寫計數器 `_generation`；(2) `LifecycleReloadGate.try_lifecycle_scope`、`transition_seq` 與唯寫 `_transition_seq`；(3) `RuntimeDispatcher.resume_from_quiesce` 單行轉發殼層；(4) `SharedCancelGroup.active_count`；(5) `ResourceCoordinator.is_daemon_host` 與 `_is_daemon_host`；(6) `ResourceAcquireSpec.in_event_chain`；(7) `_wrap_guarded_closer` 未使用的 `pkg_key` 參數（導致 `_commit_phase_or_abort:L656-660` 多進一次 `with self._lock:` 查詢 `cur_slot_pkg`）。 | `S2` + `S6`（`` `[Mode A]` ``）：直接移除上述零引用方法、唯寫欄位與無效參數，並同步收斂呼叫點簽章（詳見 §2.3 同步清單）。 |
| `P1-04` | `yscb/source/core/core/execution/runtime/services.py:L1271-1294`、`yscb/source/core/core/execution/runtime/__init__.py:L88-105, L143-388` | `D2` 拆檔殘留重匯出與過度暴露 | `` `[P1]` `` | (1) `services.py` 先前拆出 `context_vars.py` 後，`__all__` 仍殘留重匯出 `resolve_active_call_tree_id` 等 4 個 `context_vars` 符號（全倉零處由 `services` 匯入），卻漏列自身公開工廠 `make_active_bound_profiler`（`L729`）；(2) `runtime/__init__.py` 匯出 7 個僅供 `runtime/` 內部跨檔使用的私有實作型別（`HolderIdentity`、`CoordinatedExecution`、`SharedCancelGroup`、`QuiesceResumeResult`、`LocalStepExecutionSpec`、`StepContextCallbacks`、`lookup_locale_getter_dialect`），域外引用數為 `0`。 | `S6`（`` `[Mode A]` ``）：清理 `services.__all__` 殘留重匯出並補入 `make_active_bound_profiler`；自 `runtime/__init__.py` 收斂上述 7 個純內部實作符號。 |
| `P1-05` | `runtime/cli_contracts.py:L264-281` vs `event/engine.py:L43-59`；`daemon/contracts.py:L272-275` vs `runtime/dispatcher.py:L110-113`、`runtime/services.py:L601-603` | `D3` 跨檔逐字重複工具函式 | `` `[P1]` `` | (1) `cli_contracts.py` 之 `_normalize_payload_filter_local` 與 `event/engine.py` 之 `normalize_payload_filter` 逐字 100% 相同（且 `event/engine.py` 僅依賴 `core.foundation.primitives`，無任何 VFS／Space 依賴）；(2) `now_utc_and_epoch_ms` 在 `daemon/contracts.py`、`runtime/dispatcher.py`（`_now_utc_and_epoch_ms`）、`runtime/services.py` 內聯（以及 `surface/cli/render.py:L240`）重複實作 4 次。 | `S3`：`cli_contracts.py` 直接複用 `core.execution.event.normalize_payload_filter`（或下沉至 `foundation.primitives`）；將 `now_utc_and_epoch_ms` 下沉至 `core.foundation.observability` 單點共用。 |
| `P1-06` | `yscb/source/core/core/execution/runtime/services.py:L104-220, L865-1216` | `D1` SLAP 混層 + `D3` 深層閉包巢狀 | `` `[P1]` `` | (1) `_create_workspace_services_factory_impl` 長達 352 行，於單一閉包內嵌 2 個 dataclass 與 3 個 63–119 行子函式（其中 `_stat_surface_sig` 達 5 層迴圈／條件縮排），並以單元素 `list`（`active_base_fp = [""]` 等）充當可變閉包狀態盒；(2) `resolve_vfs_access_policy`（117 行，4 層縮排）將 `extra_writable_schemes` 與 `readonly_tunnel_modules` 解析混寫於同一函式。 | `S1` + `S2` + `S4` + `S5`：將無狀態 `_stat_surface_sig` 提至模組頂層並以衛句壓平至 `<=3` 層；將閉包狀態盒改為具名私有類別 `_WorkspaceServicesFactory`；將 VFS 權限解析拆為兩個子驗證函式。 |
| `P1-07` | `yscb/source/core/core/execution/daemon/service.py:L1330-1468` | `D1` SLAP 混層 | `` `[P1]` `` | `WorkspaceDaemon.on_call`（139 行）混雜 5 個抽象層次：封包欄位提取、排隊截止時間推算、`_active_rpc_calls` 閘門計數與 `ack_accepted`、`invoke_daemon_rpc` 派發加 Space 監看同步，以及 `rpc_done` 飛行日誌組裝。 | `S1`：保留 `_cond` 臨界區原地不動，按順序拆解 `_extract_inbound_rpc_meta` 與 `_log_inbound_rpc_completion` 輔助方法。 |
| `P1-08` | `yscb/source/core/core/execution/runtime/dispatcher.py:L1364-1456, L1467-1595` | `D3` 同構樣板重複 | `` `[P1]` `` | `emit_background_event` 與 `run_deferred_background_subscriber` 共享約 65% 同構 Turn 骨架（`SharedCancelGroup`、`begin_hot_turn`、`ActiveTurnSession`、`ProfilerSession`、前後 RSS 量測、`finally` 關閉與 `_emit_execution_trace`），差異僅在於核心派發閉包及是否寫入每日 `IN`/`OUT` 事件日誌。 | `S3`（遵守 20% 差異保護閘門）：提煉私有 `_run_background_event_turn(..., emit_daily_in_out: bool)` 共用上下文骨架，以顯式布林旗標保留兩者在 `DailyEventRecord` 上之語義差異。 |
| `P2-01` | `yscb/source/core/core/execution/daemon/watch_helpers.py:L349` | `D3` 冗餘布林重言式 | `` `[P2]` `` | `if not cand.is_absolute() or ((cand.drive or cand.anchor) and not cand.is_absolute()):` 為 `A or (B and A)` 邏輯重言式。 | `S4`：化簡為 `if not cand.is_absolute():`。 |
| `P2-02` | `yscb/source/core/core/execution/daemon/service.py:L344-349` | `D2` 僅測試呼叫之突變探針 | `` `[P2]` `` | `WorkspaceDaemon.drain_background_errors()` 在生產碼中為 `0` 呼叫（正式狀態查詢均透過唯讀之 `recent_background_errors` 與 `background_error_count`），僅於 `test_runtime_daemon_a.py:L1244` 與 `test_runtime_daemon_b.py:L2635` 被呼叫。 | `S6`：於 `` `[Mode A]` `` 評估刪除並將 2 處測試改斷言唯讀 `recent_background_errors`，避免生產物件殘留僅供測試清空佇列之破壞性方法。 |
| `P2-03` | `runtime/services.py:L593, L901, L1173, L1211`、`runtime/turn_session.py:L321`、`runtime/worker_entry.py:L553`、`runtime/dispatcher.py:L1932` | `D5` 魔術常數散落 | `` `[P2]` `` | 多處快取上限、時間窗與旋轉閾值直接硬編碼字面量：`max_bytes=524288, max_history_files=3`、`20_000_000` ns racy window（與 `watch_helpers.py:L40` `_CORE_TREE_RACY_WINDOW_NS` 重複）、`32`/`64`/`512`/`256` LRU 容量上限、`+ 250` ms RPC 逾時緩衝。 | `S5`：提煉具名模組常數（並共用 racy window 時間窗常數）。 |

### 2.3 Mode A 雙重驗證死碼清單與同步更新呼叫點 (Callers to Update in Sync)

下表列出所有 `` `[Mode A]` `` 刪除與簽章收斂項之 `ast refs` + `ast grep` 雙重驗證結果（均已確認**不在** `core.surface.sdk` 與 `core.surface.sdk.advanced` 公開契約中，亦無 DTO／序列化／多型誤判）：

| 目標符號與定義位置 | `ast refs` 結果 | `ast grep` 全倉 685 檔結果 | 處置動作 | 需同步更新之呼叫點（Callers to Update in Sync） |
| :--- | :--- | :--- | :---: | :--- |
| `worker_main` 舊版 `--stdin` / `argv[1]` 分支（`yscb/source/core/core/execution/runtime/worker_entry.py:L615-620`） | 僅 `worker_entry.py:L669` 入口 | `--stdin` 僅命中 `worker_entry.py:L615`；唯一孵化端 `worker_spawn.py:L440` 固定傳入 `--boot-file=` | 刪除死分支 | **無**（`0` 處外部呼叫點） |
| `PersistentRpcSession.is_connected`、`channel_generation` 與 `_generation`（`yscb/source/core/core/execution/rpc/session.py:L356, L359-368, L567`） | `0` 引用 | 僅定義處命中（`1` 檔 `1` 處） | 刪除方法與唯寫欄位 | **無**（僅移除 `session.py:L356, L567` 內部計數） |
| `LifecycleReloadGate.try_lifecycle_scope`、`transition_seq` 與 `_transition_seq`（`yscb/source/core/core/execution/runtime/gates.py:L250, L270-288, L313`） | `0` 引用 | 僅 `gates.py` 內部定義與自增（`1` 檔） | 刪除方法與唯寫欄位 | **無**（僅移除 `gates.py:L250, L313` 內部自增） |
| `RuntimeDispatcher.resume_from_quiesce`（`yscb/source/core/core/execution/runtime/dispatcher.py:L1243-1245`） | `0` 引用 | 其餘命中皆為 `WorkspaceDaemon.resume_from_quiesce` | 刪除單行轉發殼層 | **無**（`0` 處呼叫點） |
| `SharedCancelGroup.active_count`（`yscb/source/core/core/execution/runtime/coordinator.py:L139-142`） | `0` 引用 | 僅定義處命中（`1` 檔 `1` 處） | 刪除屬性 | **無**（`0` 處呼叫點） |
| `ResourceCoordinator.is_daemon_host` 屬性、`__init__` 參數與 `_is_daemon_host`（`yscb/source/core/core/execution/runtime/coordinator.py:L589-599`） | 屬性 `0` 讀取；建構子共 `4` 處傳參 | 同名命中均為 `DispatcherHostOptions` / `WorkspaceDaemon` / `lazy_sessions` 之自身欄位 | 刪除唯寫欄位與建構參數 | 1. `yscb/source/core/core/execution/runtime/dispatcher.py:L420`<br>2. `yscb/source/core/tests/test_execution_core.py:L547`<br>3. `yscb/source/core/tests/test_runtime_daemon_b.py:L1405, L1406, L1442` |
| `ResourceAcquireSpec.in_event_chain`（`yscb/source/core/core/execution/runtime/coordinator.py:L199`） | 欄位 `0` 讀取；建構子 `1` 處傳參 | 其餘命中皆為 `CallPropagationContext.in_event_chain` | 刪除未讀取欄位 | 1. `yscb/source/core/core/execution/runtime/dispatcher.py:L2213` |
| `_wrap_guarded_closer` 之 `pkg_key` 參數（`yscb/source/core/core/execution/runtime/module_slot.py:L165-173`） | 僅同檔 `L661` 呼叫 `1` 處 | 僅同檔命中（函式首行即 `_ = pkg_key` 丟棄） | 刪除廢棄參數與冗餘上鎖 | 1. `yscb/source/core/core/execution/runtime/module_slot.py:L656-663`（一併刪除僅為查詢 `cur_slot_pkg` 而取得之 `with self._lock:` 區塊） |
| `services.__all__` 殘留 `resolve_active_*` 4 項重匯出（`yscb/source/core/core/execution/runtime/services.py:L1271-1294`） | `runtime/__init__.py:L91-94` 已直連 `.context_vars` | `0` 處由 `runtime.services` 匯入該 4 符號 | 自 `services.py` 移除殘留重匯出並補列 `make_active_bound_profiler` | **無**（`services.py` 內部保留自用 `import` 即可） |
| `runtime/__init__.py` 過度暴露之 7 個域內私有符號（`HolderIdentity`, `CoordinatedExecution`, `SharedCancelGroup`, `QuiesceResumeResult`, `LocalStepExecutionSpec`, `StepContextCallbacks`, `lookup_locale_getter_dialect`） | 所有外部引用均僅限 `runtime/*.py` 同儕直連子模組 | 全倉 685 檔於 `core/execution/runtime/` 之外為 `0` 命中 | 自 `runtime/__init__.py` 之 `_LAZY_EXPORTS`、`TYPE_CHECKING` 與 `__all__` 移除 | **無**（域內同儕已直接由 `.coordinator`、`.gates`、`.step_context`、`.services` 匯入） |
| `WorkspaceDaemon.drain_background_errors`（`yscb/source/core/core/execution/daemon/service.py:L344-349`，`` `[P2]` `` 選配收斂） | `0` 生產碼引用 | 僅 2 個測試檔呼叫 | 選配刪除並改驗唯讀快照 | 1. `yscb/source/core/tests/test_runtime_daemon_a.py:L1244`<br>2. `yscb/source/core/tests/test_runtime_daemon_b.py:L2635, L2640, L2645` |

### 2.4 S1-S6 無損重構處方細節

1. **修正 RPC `HELLO.peer_pid` 握手語義（`P1-01`，`S5`）**：
   - 於 `yscb/source/core/core/execution/rpc/session.py:L230` 將 `_connect_and_handshake_socket` 發送之 `"peer_pid": endpoint.pid` 修正為 `"peer_pid": os.getpid()`，使伺服器端 `MultiplexedChannel.peer_pid` 精準記錄連入客戶端（CLI／SDK／Worker）之真實進程 PID。
   - 同步清理 `yscb/source/core/core/execution/runtime/worker_entry.py:L641-648`：移除以 Worker `os.getpid()` 冒充 `RpcEndpointInfo.pid` 之權宜寫法（若 `boot_payload` 帶父進程 PID 則填入，否則 `RpcEndpointInfo.pid` 於本地反向連線僅作目標描述，Windows Worker PID 仍由握手幀 `os.getpid()` 正確寫入 `ActiveWorkerHandle.effective_pid`）。
2. **解構 `runtime/services.py` 巨型閉包工廠與深層縮排（`P1-06`，`S1` + `S2` + `S4` + `S5`）**：
   - 將 `_create_workspace_services_factory_impl`（`L865-1216`，352 行）內無狀態之 `_stat_surface_sig`（`L880-942`）外提為模組頂層純函式 `_compute_surface_tree_signature(yscb_root: Path, host_dir: Path) -> Optional[tuple[int, int, int, bool]]`，並以 `if not root_p.is_dir(): continue` 等衛句將 5 層巢狀壓平至 `<=3` 層，同時複用 `watch_helpers.py` 之 racy-clean 時間窗常數。
   - 以私有類別 `_WorkspaceServicesFactory` 取代 `active_base_fp = [""]`、`cached_hub_agg: list[...] = []` 等可變單元素 list 閉包盒，明確將 `_resolve_hub_and_agg` 與 `for_module` 分為具名實例方法，對外工廠函式 `create_workspace_services_factory` 簽章與執行緒鎖（`self._lock`）語義保持 100% 不變。
   - 將 `resolve_vfs_access_policy`（`L104-220`）拆為 `_validate_extra_writable_schemes` 與 `_validate_readonly_tunnel_modules` 兩個單一抽象層級輔助函式。
3. **收斂跨檔重複工具與背景事件 Turn 追蹤骨架（`P1-05`、`P1-07`、`P1-08`，`S1` + `S3`）**：
   - `yscb/source/core/core/execution/runtime/cli_contracts.py:L264-281` 移除 `_normalize_payload_filter_local`，直接匯入 `core.execution.event.normalize_payload_filter`（該模組僅依賴 `core.foundation.primitives`，完全維持 `cli_contracts` 零 VFS／Space 載入保證）；將 4 處重複之 `(datetime.now(timezone.utc)..., int(time.time() * 1000))` 統一收斂為 `core.foundation.observability.now_utc_and_epoch_ms()`。
   - `yscb/source/core/core/execution/daemon/service.py:L1330-1468` 將 `WorkspaceDaemon.on_call` 之前置封包欄位解包（`task_id`、`caller_mode`、`queue_deadline`）與後置 `rpc_done` 日誌寫入拆為同類別私有輔助方法，保持 `_cond` 閘門計數邏輯集中清晰。
   - `yscb/source/core/core/execution/runtime/dispatcher.py:L1364-1595` 提煉 `_run_background_event_turn` 共用骨架，並透過顯式參數 `emit_daily_in_out: bool` 嚴格保留 `emit_background_event`（寫入 `IN`/`OUT` 每日事件紀錄）與 `run_deferred_background_subscriber`（僅寫入效能與環形飛行追蹤、不重複寫入 `IN`/`OUT`）之間 20% 的觀測語義差異。

### 2.5 測試套件六大異味審計 (T-01 ~ T-06)

針對 `test_execution_core.py`（846 行）、`test_runtime_daemon_a.py`（2,252 行）與 `test_runtime_daemon_b.py`（3,761 行）共 6,859 行測試碼之逐行審計結果如下：

1. **`` `[T-01]` `` 虛假覆蓋與未觸發之幽靈安全探針（高風險發現）**：
   - **寫入磁碟卻從未呼叫的跨模組私有匯入攔截探針**：
     - `yscb/source/core/tests/test_runtime_daemon_b.py:L686-718`（`_verify_reentry_private_import_quiesce_and_waiters`）完整建構了試圖偷取同儕私有模組之 `"peera"` 模組與 `"peera.steal"` 任務，但後續測試本體**從未呼叫 `"peera.steal"`**。
     - `yscb/source/core/tests/test_runtime_daemon_b.py:L889-931`（`_write_reentry_and_bypass_probe_modules`）建構了測試 `builtins.__import__` 繞過攔截之 `BypassTask`（`"prober.bypass"`），但呼叫端 `_verify_scoped_builtins_lifecycle_reentry_and_coalesce_lineage`（`L974-1010`）同樣**從未呼叫 `"prober.bypass"`**。兩處安全隔離斷言形同虛設。
   - **`object.__new__` 繞過建構不變量**：`yscb/source/core/tests/test_execution_core.py:L530-538` 以 `dummy = object.__new__(WorkspaceDaemon)` 跳過 `__init__`，手動塞入 3 個私有屬性後直接呼叫私有方法 `_check_and_update_offline_sync_fp()`，若建構子新增狀態將產生假陽性通過。
2. **`` `[T-02]` `` 人工 `_a`/`_b` 碎片化拆檔、145 行複製貼上標頭與夾具重複**：
   - **逐字複製之 145 行匯入標頭與大量死匯入**：`test_runtime_daemon_a.py:L1-145` 與 `test_runtime_daemon_b.py:L1-145` 係人工切檔時原封不動複製同一份 145 行匯入區塊，導致 `_a.py` 殘留超過 25 個未使用匯入（如 `SingleFlightDaemonSpawner`、`ResourceCoordinator`、`LocalModuleSlotRegistry`、`VfsHub`、`MemoryVfsProvider`、`sdk_task` 等），`_b.py` 亦殘留 `LifoResourceStack`、`PollingDirectoryWatcher`、`DaemonStopControl` 等十餘個死匯入。
   - **跨檔重複夾具與單次 Provider 樣板**：`_InMemReqDto`、`_InMemRespDto`、`_EmptyModuleProvider` 在 `_a.py` 與 `_b.py` 重複定義；`_b.py` 內部另散落 6 個同構之一次性 `ModuleProviderPort` 類別（`_LateDiskProv`、`_CascProv`、`_DProbeProv`、`_CycProv`、`_BadSpawnProv`、`_StaticDescProvider`）；`test_execution_core.py:L361-458` 與 `L707-846` 亦重複建構相同之 `_NoopCb`、`_spy_fp` 與 `dep_a`/`m1` 測試工作區，並有重複匯入 `import unittest.mock`（`L17`）與 `from unittest import mock`（`L18`）。
   - **純記憶體邏輯測試誤掛昂貴 `@e2e_test` Venv 夾具**：`_a.py` 有 5 個方法、`_b.py` 有 3 個方法完全不啟動子進程亦不使用 `self._venv_py`，卻掛載於 `_IsolatedVenvE2EFixture`（每次承受隔離虛擬環境準備成本）；且 `sanitize_caller_env` 純函式白名單測試被分散重複於 `test_execution_core.py:L463` 與 `test_runtime_daemon_b.py:L975, L1014, L1030` 共 4 處。
3. **`` `[T-03]` `` 名不副實之殘缺測試殼層（Truncated Half-Tests）**：
   - `yscb/source/core/tests/test_runtime_daemon_b.py:L1014-1026`（`_verify_proxy_credential_scrubbing_and_worker_thread_import_guard`）與 `L1030-1044`（`_verify_env_allowlist_frozen_import_guard_and_quiesce_cfg_resume`）首行均為 `_ = tmp_root`，內容僅剩 2–3 行 `sanitize_caller_env` 字典斷言；函式名稱宣稱之 `worker_thread_import_guard`、`frozen_import_guard` 與 `quiesce_cfg_resume` 測試邏輯已完全佚失或搬移，僅留誤導性空殼名稱。
4. **`` `[T-04]` `` 反向越層耦合與私有結構直探**：
   - **反向依賴上層 `core.surface`**：`yscb/source/core/tests/test_runtime_daemon_b.py:L2993` 與 `L3296` 在 `execution` 子域測試中反向匯入 `core.surface.bootstrap.system_render.format_system_result_text` 驗證 CLI 文字排版（違反 `surface -> execution` 單向測試職責邊界，CLI 渲染斷言應歸屬 `test_surface_bootstrap.py`，`execution` 測試應斷言 `DaemonStatusSnapshot` DTO）。
   - **直探私有內部方法**：`test_execution_core.py:L599` 直取 `coord._get_bucket(...)`；`L620` 向 `TurnEngine` 傳入不符合 `TaskStepExecutor` 介面之 `lambda _req: None` 假體並直呼 `mgr._lock_scope_key(...)`。
5. **`` `[T-05]` `` 模組級全域可變狀態污染風險**：
   - `yscb/source/core/tests/test_runtime_daemon_b.py:L970` 定義模組級全域可變字典 `_ACTIVE_REENTRY_DISPATCHERS: dict[str, RuntimeDispatcher] = {}` 供動態產生的模組程式碼跨層回呼（雖於 `finally` 清除，但阻礙未來同進程平行執行測試）；`L2204` 臨時覆寫 `sys.modules["yscb"]`（已有 `finally` 還原，未污染工作區檔案系統）。
6. **`` `[T-06]` `` 負向邊界、協定損毀與崩潰復原缺口**：
   - **`rpc` 線路損毀與流控上限零負向單元測試**：缺少 4-byte 長度標頭截斷／中途 EOF、非 UTF-8 或含 `NaN`／非 JSON Object 幀載荷、非法 `FrameKind`、偶數／重複／`0` 號 `stream_id` 奇偶校驗斷線、單通道 `_MAX_INBOUND_CALLS_PER_CHANNEL`（512）／`_MAX_INBOUND_CONTROLS_PER_CHANNEL`（128）過載拒絕，以及 `PersistentRpcSession` 收到 `CALL_ACCEPTED` 後斷線**嚴禁自動重試**（失敗封閉拋出 `TRANSPORT_LOST`，`DN-08`）之單元測試。
   - **`event`／`lifecycle`／`daemon` 負向邊界缺口**：缺少 `EventBatchEnvelope` 型別嚴格過濾（`True != 1`、`1.0 != 1` 與 list 欄位交集）、`LifoResourceStack.close_all_lifo()` 後延遲 `push` 之診斷攔截、`WorkerContainerLifecycle` 並發 `warmup()` 失敗回滾，以及 `WorkspaceDaemon` 面對損毀或陳舊死進程 `daemon.json` 端點檔之接管復原測試；另須補齊前述未呼叫之 `"peera.steal"` 與 `"prober.bypass"` 負向拒絕斷言。

### 2.6 測試檔案與方法級 1:1 整併映射表

#### A. 檔案級 1:1 處置總表（共 3 檔：`Keep: 1`、`Merge: 2`、`Delete: 0`）

| 現有測試檔案 | 物理行數 | 處置動作 | 目標歸宿檔案（1:1 子系統對齊） | 處置理由與架構收益 |
| :--- | :---: | :---: | :--- | :--- |
| `yscb/source/core/tests/test_execution_core.py` | 846 | `` `[Keep]` `` | `yscb/source/core/tests/test_execution_core.py`（保留並純化為 `LogicalTestFixture` 快速單元測試軌） | 收納所有零子進程之 `event`、`lifecycle`、`rpc` 與 Tier-0 `runtime`/`daemon` 純邏輯單元測試（吸收自 `_a`/`_b` 抽離之 8 個零子進程測試與 4 處重複 `sanitize_caller_env`），並將 2 個啟動真實 Tier-1 子進程之 `HotWorkerPool` 測試移交 E2E 軌。 |
| `yscb/source/core/tests/test_runtime_daemon_a.py` | 2,252 | `` `[Merge]` `` | 按真實子系統職責整併為：<br>1. `yscb/source/core/tests/test_execution_runtime.py`（`core.execution.runtime` 整合／E2E）<br>2. `yscb/source/core/tests/test_execution_daemon.py`（`core.execution.daemon` 整合／E2E）<br>3. 純邏輯項回歸 `test_execution_core.py` | 徹底消除無語義之 `_a`/`_b` 人工切檔與 145 行複製貼上死匯入標頭，抽共用 `_StaticModuleProvider` 與 DTO 夾具，實現 `test_<subsystem>.py` 1:1 單一職責歸屬。 |
| `yscb/source/core/tests/test_runtime_daemon_b.py` | 3,761 | `` `[Merge]` `` | 同上整併入 `test_execution_runtime.py`、`test_execution_daemon.py` 與 `test_execution_core.py`（2 處 `format_system_result_text` 渲染斷言移交 `test_surface_bootstrap.py`） | 補齊未呼叫之 `"peera.steal"`／`"prober.bypass"` 安全斷言，收斂 2 個名不副實之殘缺環境變數測試，解除對 `core.surface` 之反向匯入耦合。 |

#### B. 方法級全量 1:1 映射表（涵蓋全部 37 個測試方法 — 第 1 部分：`test_execution_core.py` + `test_runtime_daemon_a.py`）

| 來源檔案 | 現有測試方法（行號） | 動作 | 目標檔案與整併／強化處方 |
| :--- | :--- | :---: | :--- |
| `test_execution_core.py` | `test_event_and_lifecycle`（`L491-492` / `L104-202`） | `` `[Keep]` `` | 留駐 `test_execution_core.py`；補入 `True != 1` 型別嚴格過濾、延遲 `push` 診斷與 `warmup` 失敗回滾負向斷言（`` `[T-06]` ``）。 |
| `test_execution_core.py` | `test_execution_rpc`（`L494-495` / `L235-358`） | `` `[Keep]` `` | 留駐 `test_execution_core.py`；補入 `HELLO.peer_pid == os.getpid()`、截斷幀／損毀 JSON／非法 `stream_id`／通道 512 並發上限與 `CALL_ACCEPTED` 斷線禁重試負向測試（`` `[T-06]` ``）。 |
| `test_execution_core.py` | `test_worker_pool_hot_fast_path`（`L497-498` / `L361-458`） | `` `[Merge]` `` | 移入 `test_execution_runtime.py`（實際孵化 Tier-1 Worker 子進程），與 `test_worker_pool_single_fingerprint_reuse_and_toctou_consistency` 共用單一工作區建構夾具。 |
| `test_execution_core.py` | `test_runtime_caller_env_allowlist`（`L500-501` / `L463-485`） | `` `[Merge]` `` | 留駐 `test_execution_core.py`，吸收並合併 `_b.py:L975, L1014, L1030` 散落之全部 `sanitize_caller_env` 代理憑證與白名單案例。 |
| `test_execution_core.py` | `test_inspect_spawn_probe_readonly_and_offline_boot_catchup`（`L503-539`） | `` `[Keep]` `` | 留駐 `test_execution_core.py`（並吸收 `_b.py:L2937` `_verify_c5_spawn_probe`）；改以公開離線簽章輔助函式或完整最小建構取代 `object.__new__(WorkspaceDaemon)`（`` `[T-01]` ``）。 |
| `test_execution_core.py` | `test_coordinator_release_promotes_waiter_even_on_os_lock_release_error`（`L541-612`） | `` `[Keep]` `` | 留駐 `test_execution_core.py`；移除 `is_daemon_host=False` 廢棄參數並改由協調器公開執行行為驗證，減少直探 `_get_bucket`（`` `[T-04]` ``）。 |
| `test_execution_core.py` | `test_cold_event_turn_enforces_op_lock_before_reentry_lock`（`L614-675`） | `` `[Keep]` `` | 留駐 `test_execution_core.py`；改傳合規 `_SampleStepExecutor` 取代無效 `lambda _req: None` 假體。 |
| `test_execution_core.py` | `test_worker_signal_transport_lost_annotation`（`L677-705`） | `` `[Keep]` `` | 留駐 `test_execution_core.py`（純邏輯信號退出碼註記單元測試）。 |
| `test_execution_core.py` | `test_worker_pool_single_fingerprint_reuse_and_toctou_consistency`（`L707-846`） | `` `[Merge]` `` | 移入 `test_execution_runtime.py`（孵化真實 Tier-1 子進程），消除重複 `_NoopCb` 與 `_spy_fp` 樣板。 |
| `test_runtime_daemon_a.py` | `test_coalesce_and_reentrancy`（`L2192` / `L373-439`） | `` `[Merge]` `` | 移入 `test_execution_core.py`（零子進程 Tier-0 協調器邏輯測試，卸除 `@e2e_test` Venv 夾具開銷）。 |
| `test_runtime_daemon_a.py` | `test_coord_edge_cases`（`L2197` / `L443-531`） | `` `[Merge]` `` | 移入 `test_execution_core.py`（零子進程 Tier-0 `PREEMPT`／同鍵序列化／訂閱失敗邊界單元測試）。 |
| `test_runtime_daemon_a.py` | `test_step5_quiesce_draining_no_deadlock`（`L2202` / `L1435-1505`） | `` `[Merge]` `` | 移入 `test_execution_core.py`（零子進程 `LifecycleReloadGate` 排空不死結單元測試）。 |
| `test_runtime_daemon_a.py` | `test_step5_cycle_and_cross_proc_reentrancy`（`L2207` / `L535-769`） | `` `[Merge]` `` | 整併入 `test_execution_runtime.py`（跨進程 Tier-1 Worker 重入與呼叫環偵測 E2E）。 |
| `test_runtime_daemon_a.py` | `test_global_quiesce_and_controls`（`L2212` / `L773-899`） | `` `[Merge]` `` | 整併入 `test_execution_daemon.py`（`WorkspaceDaemon` 全域 `QUIESCE`／`RELOAD`／`STOP` 控制面 E2E）。 |
| `test_runtime_daemon_a.py` | `test_core_diff_handoff_and_diagnostics`（`L2217` / `L903-1042`） | `` `[Merge]` `` | 整併入 `test_execution_runtime.py`（`CallPropagationContext` 11 欄位傳播與 Worker 淘汰診斷 E2E）。 |
| `test_runtime_daemon_a.py` | `test_ttl_periodic_and_worker_pool_stop`（`L2222` / `L1046-1183`） | `` `[Merge]` `` | 整併入 `test_execution_daemon.py`（Daemon 閒置 TTL、週期排程與 Worker Pool 停機收斂 E2E）。 |
| `test_runtime_daemon_a.py` | `test_daemon_shell_and_controls`（`L2227` / `L1187-1431`） | `` `[Merge]` `` | 整併入 `test_execution_daemon.py`（Daemon 控制協定、`CONFIG_CHANGED_EVENT` 與損毀 `daemon.json` 復原測試）。 |
| `test_runtime_daemon_a.py` | `test_watcher_poll_interval_and_env_lease_di`（`L2232` / `L1509-1695`） | `` `[Merge]` `` | 拆歸對口檔案：Watcher 輪詢間隔歸入 `test_execution_daemon.py`；`env_lease_provider` DI 歸入 `test_execution_runtime.py`。 |
| `test_runtime_daemon_a.py` | `test_observability_logs_and_single_owner`（`L2237` / `L1699-1848`） | `` `[Merge]` `` | 移入 `test_execution_core.py`（零子進程 `FlightLogRouter` 與 `ConfigStore` 單一寫入者邏輯測試）。 |
| `test_runtime_daemon_a.py` | `test_tier1_profiler_merge_mem_and_fail_open`（`L2242` / `L1852-1988`） | `` `[Merge]` `` | 整併入 `test_execution_runtime.py`（Tier-1 子進程 Profiler Span 與記憶體增量合併 E2E）。 |
| `test_runtime_daemon_a.py` | `test_daemon_flight_logs_ring_summary_and_core_sig_cache`（`L2247` / `L1992-2120`） | `` `[Merge]` `` | 整併入 `test_execution_daemon.py`（Daemon 環形飛行摘要與核心樹簽章快取 E2E）。 |
| `test_runtime_daemon_a.py` | `test_loader_autodiscovery`（`L2251` / `L2124-2180`） | `` `[Merge]` `` | 移入 `test_execution_core.py`（零子進程 `ProtectedModuleLoader` 自動探索與 `sys.modules` 無殘留單元測試）。 |

#### C. 方法級全量 1:1 映射表（第 2 部分：`test_runtime_daemon_b.py` 全部 15 個方法）

| 來源檔案 | 現有測試方法（行號） | 動作 | 目標檔案與整併／強化處方 |
| :--- | :--- | :---: | :--- |
| `test_runtime_daemon_b.py` | `test_run_process_contracts`（`L3690` / `L182-409`） | `` `[Merge]` `` | 整併入 `test_execution_runtime.py`（`TaskContext.run_process` 進程樹逾時／取消／`stdin`／環境清洗契約 E2E）。 |
| `test_runtime_daemon_b.py` | `test_skip_module_init_gate_and_cold_migration`（`L3695` / `L413-552`） | `` `[Merge]` `` | 移入 `test_execution_core.py`（零子進程 `skip_module_init` 冷遷移閘門與事件退化邏輯測試）。 |
| `test_runtime_daemon_b.py` | `test_cross_ws_gated_and_surface_racy_clean`（`L3700` / `L556-672`） | `` `[Merge]` `` | 移入 `test_execution_core.py`（零子進程跨工作區 `GATED` 權限剝離與 `services.py` racy-clean 簽章失效邏輯測試）。 |
| `test_runtime_daemon_b.py` | `test_reentry_private_import_quiesce_and_waiters`（`L3705` / `L676-885`） | `` `[Merge]` `` | 整併入 `test_execution_runtime.py`；**必須補上對 `"peera.steal"` 之實際呼叫與 `MODULE_DEGRADED`／`ImportError` 拒絕斷言**（修復 `` `[T-01]` `` 幽靈安全探針）。 |
| `test_runtime_daemon_b.py` | `test_scoped_builtins_lifecycle_reentry_and_coalesce_lineage`（`L3710` / `L974-1010`） | `` `[Merge]` `` | 整併入 `test_execution_runtime.py`；**補上對 `"prober.bypass"` 之實際呼叫斷言**（`` `[T-01]` ``），並消除模組級全域字典 `_ACTIVE_REENTRY_DISPATCHERS`（`` `[T-05]` ``）。 |
| `test_runtime_daemon_b.py` | `test_proxy_credential_scrubbing_and_worker_thread_import_guard`（`L3715` / `L1014-1026`） | `` `[Merge]` `` | 實質僅測 3 行 `sanitize_caller_env`（`` `[T-03]` `` 名不副實空殼）：併入 `test_execution_core.py::test_runtime_caller_env_allowlist` 後移除原方法。 |
| `test_runtime_daemon_b.py` | `test_env_allowlist_frozen_import_guard_and_quiesce_cfg_resume`（`L3720` / `L1030-1044`） | `` `[Merge]` `` | 實質僅測 2 行 `sanitize_caller_env`（`` `[T-03]` `` 名不副實空殼）：併入 `test_execution_core.py::test_runtime_caller_env_allowlist` 後移除原方法。 |
| `test_runtime_daemon_b.py` | `test_quiesce_dynamic_routes_coalesce_cascade_and_late_modules_watch`（`L3725` / `L1055-1484`） | `` `[Merge]` `` | Daemon 動態路由熱重載與延遲 `modules/` 目錄監看歸入 `test_execution_daemon.py`；末尾純 `ResourceCoordinator` 跨工作區鎖測試（`L1405-1470`，同步移除 `is_daemon_host` 死參數）歸入 `test_execution_core.py`。 |
| `test_runtime_daemon_b.py` | `test_boot_file_cleanup_and_tier0_slot_aba`（`L3730` / `L1488-1791`） | `` `[Merge]` `` | `.wboot_*.json` 孵化失敗清理 E2E 歸入 `test_execution_runtime.py`；`LocalModuleSlotRegistry` Tier-0 槽位 ABA 競態單元測試歸入 `test_execution_core.py`。 |
| `test_runtime_daemon_b.py` | `test_module_public_sdk_dag_and_reload`（`L3735` / `L2192-2326`） | `` `[Merge]` `` | 整併入 `test_execution_runtime.py`（含 Public SDK DAG 循環偵測、多工作區隔離與 Tier-1 熱重載 E2E）。 |
| `test_runtime_daemon_b.py` | `test_venv_group_case_insensitive_contract`（`L3740` / `L2033-2046`） | `` `[Merge]` `` | 移入 `test_execution_core.py`（14 行 `ModuleDescriptor` 純建構校驗單元測試，卸除 `@e2e_test` Venv 夾具）。 |
| `test_runtime_daemon_b.py` | `test_periodic_persistence_long_ttl_and_bg_errors`（`L3745` / `L2330-2670`） | `` `[Merge]` `` | 整併入 `test_execution_daemon.py`（`PeriodicTriggerLoop` 狀態持久化、時鐘回撥、Symlink 防護與長週期 Idle TTL 豁免）。 |
| `test_runtime_daemon_b.py` | `test_background_only_event_subscriptions`（`L3750` / `L2680-2933`） | `` `[Merge]` `` | 整併入 `test_execution_daemon.py`（`background_only` 延遲事件合併、立即排空與背景防環）。 |
| `test_runtime_daemon_b.py` | `test_watcher_yield_spawn_probe_and_worker_memory_monitor`（`L3755` / `L2937-3290`） | `` `[Merge]` `` | Watcher 禮讓前景與閒置 Worker RSS 淘汰留駐 `test_execution_daemon.py`；純單元測試 `_verify_c5_spawn_probe`／`_verify_s4_memory_monitor_unit` 移入 `test_execution_core.py`；`L2993` `format_system_result_text` 渲染斷言移交 `test_surface_bootstrap.py`（`` `[T-04]` ``）。 |
| `test_runtime_daemon_b.py` | `test_daemon_live_execution_inspection`（`L3760` / `L3294-3679`） | `` `[Merge]` `` | 整併入 `test_execution_daemon.py`（斷言 `DaemonStatusSnapshot` 之 `in_flight_tasks`／`active_locks`／`quiesce_state` DTO）；`L3296` `format_system_result_text` CLI 文字渲染斷言移交 `test_surface_bootstrap.py`（`` `[T-04]` ``）。 |

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. **架構健康度總評（`P0: 0`、`P1: 8`、`P2: 3`）**：`core/execution` 全域 36 個生產檔（22,068 行）展現高度嚴謹之工程品質——域內單向 DAG（`daemon -> runtime -> lifecycle -> event` + `rpc`）零違規、零循環／延遲匯入、零資源或鎖洩漏，且六大核心並行狀態機均通過「三不拆閘門」反詰，無須亦不應按 LOC 強行拆碎。
  2. **關鍵生產碼收斂重點**：最值得優先落地之 `` `[P1]` `` 項目為修正 `rpc/session.py:L230` 客戶端握手誤傳伺服器 `endpoint.pid` 之契約語義瑕疵（`P1-01`）、於 `` `[Mode A]` `` 刪除 `worker_entry.py:L615-620` 舊版 `--stdin`／裸 `argv[1]` 啟動死分支（`P1-02`）、移除經 `ast refs` + `ast grep` 雙重驗證之 7 組零引用方法／唯寫欄位與 `runtime/__init__.py` 過度暴露之 7 個域內私有符號（`P1-03`、`P1-04`），以及解構 `runtime/services.py` 352 行深層閉包工廠與收斂 2 組跨檔逐字重複工具（`P1-05`、`P1-06`）。
  3. **測試套件整併與防線補強（3 檔：`Keep: 1`、`Merge: 2`、`Delete: 0`）**：現有 `test_runtime_daemon_a.py` 與 `test_runtime_daemon_b.py`（合計 6,013 行）存在嚴重人工切檔碎片化、145 行複製貼上死匯入、2 處寫入磁碟卻從未呼叫之幽靈安全探針（`"peera.steal"` 與 `"prober.bypass"`）、2 個名不副實之殘缺環境變數空殼測試、2 處反向匯入 `core.surface` 渲染器，以及 `rpc` 幀損毀／流控上限／`CALL_ACCEPTED` 斷線禁重試負向單元測試缺口。
- **後續建議（選填）**：
  1. **銜接下游交付工作流**：建議於全倉 Mode A 審計彙整後，將本分片納入 Core 清理批次計畫（`aw.batch` 下轄 `code.full` 子計畫），分為兩步原子落地：
     - **Step A（生產碼 Mode A 收斂）**：修正 `HELLO.peer_pid`、刪除 `P1-02`～`P1-04` 雙重驗證死碼並同步更新 §2.3 列出之 4 個檔案呼叫點、完成 `services.py` `_WorkspaceServicesFactory` 與重複工具函式提煉（若將 `now_utc_and_epoch_ms` 下沉至 `core.foundation.observability`，可與 R01 Foundation 清理批次協同執行）。
     - **Step B（測試 1:1 子系統重整與 T-01／T-06 補強）**：依 §2.6 映射表將 3 檔 37 個測試方法重整為 `test_execution_core.py`（純 `LogicalTestFixture` 快速單元軌）、`test_execution_runtime.py` 與 `test_execution_daemon.py`，補齊 `"peera.steal"`／`"prober.bypass"` 實際呼叫斷言及 `rpc` 協定損毀／`TRANSPORT_LOST` 失敗封閉負向測試，並將 2 處 `format_system_result_text` 斷言歸還 `test_surface_bootstrap.py`。

- [x] 確認開發者對調研結論與後續方向之拍板
