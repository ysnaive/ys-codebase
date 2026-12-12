# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 執行引擎、Daemon 與併發狀態機瘦身 (sub_03)  
> 建立日期：2026-12-12  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 移除 `COALESCE` 與 `StepFlight` | 移除 `ConcurrencyMode.COALESCE`、`StepFlight`、`FlightCallerRegistration`、`compute_coalesce_context_suffix`、`coalesce_participant_count` 與 `coalesced` 欄位；保留 `PARALLEL`、`SERIALIZE`、`PREEMPT` 與 `PriorityHandle`。 | P0 | [P00:DR-01] |
| **FR-02** | Daemon `core` 異動安全停機退出 | 移除 `handoff_lease.json`、`_spawn_handoff_successor`、`self_restart_argv` 與 `DaemonStopControl.core_handoff`；偵測到 `core` 異動時排空安全停機並清端點釋鎖，由下次呼叫透過 `auto_spawn` 拉起新版；`CONTROL_RELOAD`/`CONTROL_RESUME` 回報 `restart_required: True`。 | P0 | [P00:DR-02] |
| **FR-03** | 核心模組樹純記憶體快照 | 移除 `core_sig_cache.json` 磁碟快取與 20ms racy-clean 掃描，改為純記憶體內容 SHA-256 快照（含 `manifest.json` 預設欄位正規化）偵測 `.modules/core/` 實質變動，避免回滾重物化 `mtime_ns` 誤報。 | P0 | [P00:DR-02] |
| **FR-04** | 移除跨進程 `.pin` 借鎖原語 | 移除 `filesystem/fs/lock.py` 之 `CrossProcessLockPaths`、`read_live_owner_dict`、`write_cross_proc_owner_json`、`acquire_verified_cross_proc_pin`、`unlink_owner_under_pin` 與 `coordinator.py`/`gates.py` 跨進程借鎖分支；保留單檔 `FileLock`、同進程 `SERIALIZE -> SERIALIZE` 重入與 `ColdInstallerLockManager` 同進程租約升降級。 | P0 | [P00:DR-03] |
| **FR-05** | 收斂 `rpc/channel.py` 交棒輪詢與佇列抽刪 | 移除 `DAEMON_HANDOFF_FILENAME`、`build_handoff_lease_dict`、`read_active_handoff_boot_id`、`wait_for_handoff_daemon_endpoint` 與 `_drop_unsent_call_start_locked`；保留雙向多工、`close_when_idle`、`flush_inbound_controls`、`PING/PONG` 與 `PersistentRpcSession` 經 `on_reconnect_wait` 重連。 | P0 | [P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 同進程內 `SERIALIZE -> SERIALIZE` 巢狀重入同一 `resource_key` | 依記憶體 `HolderIdentity` 放行合法重入；涉及 `PREEMPT` 之同鍵重入拋 `ILLEGAL_LOCK_REENTRANCY`。 |
| **EC-02** | 熱/冷模式下 `core` 模組異動後觸發 `reload` 或 `quiesce -> resume` | Daemon 排空在途請求後安全關閉並刪除 `daemon.json`、釋放 `daemon.lock`；下次請求若 `auto_spawn=True` 自動拉起新版 Daemon。 |
| **EC-03** | 同進程冷模式 `installer.lock` 共享鎖內巢狀執行寫入型任務 | `ColdInstallerLockManager` 正常執行同進程共享→獨占升級與完成後降級回共享，不依賴 `.pin`/`.owner.json`。 |
| **EC-04** | `PersistentRpcSession` 呼叫端在 `was_accepted=False` 時舊 Daemon 剛停機 | 透過 `on_reconnect_wait` 回呼（或端點檔重現）重連新 Daemon；若已 `was_accepted=True` 才斷線，恆回 `was_accepted=True, transport_lost=True` 不重試。 |
| **EC-05** | `MultiplexedChannel.call` 出站後立刻觸發 `cancel_token` | 統一發送 `CANCEL` 幀並等待寬限視窗結算，不從佇列中段抽刪元素。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 代碼精簡與結構清淨 | 目標模組零殘留 `handoff_lease`、`StepFlight`、`COALESCE`、`.pin`/`CrossProcessLockPaths`；維持 `gate0` 100% 靜態合規（`-B` 與 `-O -B`）及 15 階段物理拔除測試通過。 |
| **NFR-02** | 併發與資源零洩漏 | 既有核心測試套件（`gate0`、`unplug`、`foundation_fs`、`runtime_daemon`、`surface_sdk`、`rc_e2e`、`surface_cli_e2e`）雙模 0 `ResourceWarning`、0 死鎖與 0 殘留子進程。 |
| **NFR-03** | 活規格 1:1 同步 | 對應 `core_v2/sub_module_design/` 活規格同步移除已廢棄機制並反映新停機退出契約。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `SharedCancelGroup` 同時被 `dispatcher.py` 之 `TurnScope` 合併取消使用，拔除 `StepFlight` 時須確認保留或替換 `dispatcher.py` 之取消組裝而不遺漏解除註冊。
- **`[!NOTE]`** `surface/bootstrap/factory.py` 與 `system_module.py` 存在 `core_handoff` / `need_handoff` / `handoff` 鍵呼叫端，必須同步更新為 `core_restart` / `need_restart` / `restart_required`（並驗證 `core.daemon.reload` / `core.install` 閉環）。
- **`[!NOTE]`** `core_v2/tests/_harness.py` 與 `test_rc_e2e.py`、`test_runtime_daemon.py` 有大量交棒與 `COALESCE` / `.pin` 測試輔助，須依 `testing-sop` 鐵律 4 同步純化，嚴禁留下歷史墓碑測試。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[1] Core 異動停機流 (取代 handoff_lease.json 交棒):
    Watcher / CONTROL_RELOAD / CONTROL_RESUME 偵測 core 樹純記憶體內容 SHA-256（含 manifest.json 預設欄位正規化）異動
      -> 回報 {"ok": True, "reloaded": False, "restart_required": True}
      -> WorkspaceDaemon.request_shutdown(force=False) -> 排空在途請求 -> 關埠刪 daemon.json 釋放 daemon.lock -> 乾淨退出
      -> 下次 CLI / SDK 請求 -> SingleFlightDaemonSpawner (auto_spawn) 拉起新版 Daemon

[2] 併發協調精簡流 (取代 StepFlight / COALESCE 與跨進程 .pin 借鎖):
    RuntimeDispatcher._coordinate_and_dispatch_step()
      -> ResourceCoordinator.execute(spec, leader_fn)
         ├── PARALLEL  -> 不搶鎖直接執行
         ├── SERIALIZE -> 單檔 res_<hash>.lock + 同進程 HolderIdentity 重入檢查 (限 SERIALIZE->SERIALIZE)
         └── PREEMPT   -> 取消同鍵活躍執行者 + 搶佔重跑 (同鍵重入拋 ILLEGAL_LOCK_REENTRANCY)

[3] 冷模式安裝鎖流 (取代 .pin / .owner.json 三件式):
    ColdInstallerLockManager -> 單檔 installer.lock (共享/獨占) + 同進程 leases 表升降級
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb.py` | Modify | 移除 L1360 `core_handoff=False` 與 L178 `--json` 封套 `"coalesced": False` |
| `core_v2/source/core/core/filesystem/fs/lock.py` | Modify | 移除 `CrossProcessLockPaths`、`read_live_owner_dict`、`write_cross_proc_owner_json`、`acquire_verified_cross_proc_pin`、`unlink_owner_under_pin`、`_spawn_deferred_owner_unlink` 及未用匯入 |
| `core_v2/source/core/core/filesystem/fs/__init__.py` | Modify | 移除已刪除 `.pin` / owner 符號匯出 |
| `core_v2/source/core/core/execution/rpc/channel.py` | Modify | 移除 `DAEMON_HANDOFF_FILENAME`、`build_handoff_lease_dict`、`read_active_handoff_boot_id`、`wait_for_handoff_daemon_endpoint`、`_drop_unsent_call_start_locked` 與 `_OutboundFrameItem.call_start_sid`；簡化 `_wait_before_rpc_retry` 與 `PersistentRpcSession` |
| `core_v2/source/core/core/execution/rpc/__init__.py` | Modify | 移除交棒相關符號匯出 |
| `core_v2/source/core/core/execution/daemon/service.py` | Modify | 移除 `handoff_lease.json`、`self_restart_argv`、`_spawn_handoff_successor`、`DaemonStopControl.core_handoff`、`core_sig_cache.json`；改純記憶體內容 SHA-256 快照（含 `manifest.json` 預設欄位正規化）與安全停機退出；移除 RPC `coalesced` 欄位 |
| `core_v2/source/core/core/execution/runtime/contracts.py` | Modify | 移除 `ConcurrencyMode.COALESCE`、`TaskOutcome.coalesced` 與空殼 `CoordinatorPort`（保留 `TaskMetadata.equivalence_fn` / `BoundTask.compute_normalized_equivalence` 公開 DSL 簽名） |
| `core_v2/source/core/core/execution/lifecycle/engine.py` | Modify | 移除 `StepExecutionResult.coalesced` 與相關參數傳遞 |
| `core_v2/source/core/core/execution/runtime/coordinator.py` | Modify | 移除 `StepFlight`、`FlightCallerRegistration`、COALESCE 單飛邏輯、`coalesce_participant_count`、`CoordinatedExecution.{is_follower,caller_slot_id}`、`ResourceAcquireSpec` 單飛專用欄位、跨進程 `.pin` 借鎖與 `.chain.lock`/`.chain.json` 跨進程鏈路；保留 `PriorityHandle`、`SharedCancelGroup`、`HolderIdentity`、同進程 `SERIALIZE -> SERIALIZE` 重入與 `PREEMPT` |
| `core_v2/source/core/core/execution/runtime/gates.py` | Modify | 移除 `compute_coalesce_context_suffix`、`ColdInstallerLockManager` 跨進程 `.pin` / `owner_path` 分支；`QuiesceResumeResult.need_handoff` 改名為 `need_restart` |
| `core_v2/source/core/core/execution/runtime/dispatcher.py` | Modify | 移除 `_run_neutral_coalesce_flight`、`_finalize_coalesce_post_step`、`_drain_flight_step5`、`coordinator` 屬性、`COMPUTE_EQUIV` 調用與 `StepFlight` / `coalesced` 傳遞 |
| `core_v2/source/core/core/execution/runtime/step_host.py` | Modify | 移除 `compute_coalesce_context_suffix`、`compute_isolated_equiv_key`、`coalesced` 傳遞（保留 `EquivCallContext` 供 `map_event_batch` 復用） |
| `core_v2/source/core/core/execution/runtime/module_slot.py` | Modify | 移除死方法 `compute_equiv_locally` |
| `core_v2/source/core/core/execution/runtime/worker_entry.py` | Modify | 移除 L212 `coalesced=rep.coalesced` 與 `_handle_compute_equiv` |
| `core_v2/source/core/core/execution/runtime/wire.py` | Modify | 移除 `coalesced` 欄位、`WorkerCommandKind.COMPUTE_EQUIV` 與 `WorkerEquivReply` |
| `core_v2/source/core/core/execution/runtime/__init__.py` | Modify | 移除 `CoordinatorPort`、`StepFlight`、`FlightCallerRegistration`、`WorkerEquivReply`、`compute_coalesce_context_suffix` 等匯出 |
| `core_v2/source/core/core/surface/cli/entrypoint.py` | Modify | 移除 L1164/1185/1219 三處 `coalesced=outcome.coalesced` |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | 移除 `build_daemon.self_restart_argv`、`_default_daemon_restart_argv()`、`_LazyDispatcherProxy.coordinator` 與 L4335 `coalesced=reply.coalesced`；將 `core_handoff` 改名 `core_restart` 並將 L2582 `handoff` 鍵改為 `restart_required` |
| `core_v2/source/core/core/surface/bootstrap/system_module.py` | Modify | 將 `schedule_post_close_daemon_sync(..., core_restart=...)` 更名；修正 L1113 `reloaded is False and not reply.get("restart_required")` 防重打 `CONTROL_RELOAD`；更新 `core.daemon.reload` 回報 `restart_required` |
| `core_v2/sub_module_design/execution/{daemon,rpc,runtime,lifecycle,event}.md`、`filesystem/fs.md`、`surface/{sdk,composition_and_bootstrap}.md` | Modify | 同步活規格移除交棒、`COALESCE`/`StepFlight`、`CoordinatorPort`、`self_restart_argv` 與 `.pin` 三件式鎖 |
| `core_v2/tests/{_boot,_harness,test_foundation_fs,test_runtime_daemon,test_metadata_packaging,test_surface_sdk,test_rc_e2e,test_surface_cli_e2e,test_gate0}.py` | Modify | 同步 `_boot.py` 與測試套件，移除廢棄交棒/`COALESCE`/`.pin` 測試並驗證安全停機 + `auto_spawn` 與單檔鎖／同進程重入行為 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 保留 `SharedCancelGroup` 供 `dispatcher.py` 之 `TurnScope` 統一管理多取消源（僅自 `StepFlight` 移除使用方，避免無謂重寫 `TurnScope` 取消組裝）。
- **[P02:DR-02]** `CONTROL_RELOAD` / `CONTROL_RESUME` 與 `core.daemon.reload` 統一以 `"restart_required": bool` 取代原 `"handoff": bool`；`QuiesceResumeResult` 欄位由 `need_handoff` 改名為 `need_restart`，`DaemonStopControl` 移除 `core_handoff`；`system_module.py` 與 `factory.py` 在 `reloaded is False` 檢查須同時排除 `restart_required=True` 以免對停機中 Daemon 重打 `CONTROL_RELOAD`。
- **[P02:DR-03]** 依 `CodeQualityStandards.md D2` 連帶移除因 `COALESCE`/`.pin` 拔除而 100% 淪為死碼之內部鏈路：空殼 `CoordinatorPort`、`WorkerCommandKind.COMPUTE_EQUIV` / `WorkerEquivReply` / `compute_isolated_equiv_key` / `compute_equiv_locally` / `_handle_compute_equiv`、以及 `coordinator.py` 跨進程 `.chain.lock`/`.chain.json` 磁碟 I/O（保留凍結公開 SDK DSL `@task(..., equivalence_fn=...)` 與 `TaskMetadata.equivalence_fn` / `BoundTask.compute_normalized_equivalence` 簽名不破壞下游宣告相容性）。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core/execution/runtime/contracts.py
class ConcurrencyMode(Enum):
    PARALLEL = "parallel"
    SERIALIZE = "serialize"
    PREEMPT = "preempt"

@dataclass(frozen=True, slots=True)
class TaskOutcome(Generic[TOut_co]):
    ok: bool
    value: Optional[TOut_co] = None
    error: Optional[ErrorDetail] = None
    event_diagnostics: tuple[ErrorDetail, ...] = ()
    teardown_diagnostics: tuple[ErrorDetail, ...] = ()
    executed_hot: bool = False
    rendered_text: Optional[str] = None
    exit_code: Optional[int] = None

# core/execution/daemon/service.py
@dataclass(frozen=True, slots=True)
class DaemonStopControl:
    force: bool = False

class WorkspaceDaemon(InboundCallHandler):
    def __init__(self, workspace_root: HostPath, cache_dir: HostPath, dispatcher: RuntimeDispatcher, *, watcher_config: Optional[DaemonWatcherConfig] = None, ...) -> None: ...  # 移除 self_restart_argv
    def request_shutdown(self, *, force: bool = False) -> None: ...

# core/surface/bootstrap/{factory,system_module}.py
class WorkspaceKernel:
    def build_daemon(self, *, idle_ttl_sec: Optional[float] = None, watcher_config: Optional[DaemonWatcherConfig] = None, ...) -> WorkspaceDaemon: ...  # 移除 self_restart_argv

class SystemKernelPort(Protocol):
    def schedule_post_close_daemon_sync(self, *, quiesced: bool, quiesce_epoch: Optional[int], core_restart: bool = False) -> None: ...

# core/execution/runtime/gates.py
@dataclass(frozen=True, slots=True)
class QuiesceResumeResult:
    started: bool
    need_restart: bool

# core/execution/runtime/coordinator.py
@dataclass(frozen=True, slots=True)
class CoordinatedExecution(Generic[TResult]):
    outcome: Optional[TResult] = None

class ResourceCoordinator:
    def execute(
        self,
        spec: ResourceAcquireSpec,
        leader_fn: Callable[[PriorityHandle, CancellationToken], TResult],
        *,
        extract_release_guard: Optional[Callable[[TResult], Optional[threading.Event]]] = None,
    ) -> CoordinatedExecution[TResult]: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：同進程非 `SERIALIZE -> SERIALIZE` 同鍵重入拋 `YscbError(ErrorCode.ILLEGAL_LOCK_REENTRANCY)`；跨進程爭奪同一 `FileLock` 依逾時拋 `YscbError(ErrorCode.TASK_TIMEOUT)` 或取消拋 `TaskCancelledException`；`core` 異動後 Daemon 排空停機，`CONTROL_RELOAD` / `CONTROL_RESUME` 回傳 `{"ok": True, "reloaded": False, "restart_required": True, ...}`。
- **階段決策紀錄**：`[P03:DR-01]` 移除 `StepFlight` 後，`leader_fn` 簽名簡化為 `(PriorityHandle, CancellationToken) -> TResult`，`CoordinatedExecution` 亦移除 `is_follower` 與 `caller_slot_id` 欄位。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 皆已於介面簽名與實作清單完整對齊
- [x] **邊界防護**：EC-01 ~ EC-05 皆有具體錯誤攔截與降級策略
- [x] **依賴純淨**：100% 符合 NFR-01 ~ NFR-03 約束
- **靈魂拷問與防護解法**：
  1. *移除 `handoff_lease.json` 後，冷升級 `core`（`core.install` / `core.daemon.reload`）期間 Daemon 會不會誤拉雙實例？* 解法：舊 Daemon 嚴格先關監聽埠、刪除 `daemon.json` 並釋放 `daemon.lock` 後才退出；下次請求由 `SingleFlightDaemonSpawner` 經 `spawn.lock` + `spawn_lease.json` 單飛拉起新 Daemon，無雙實例競態。
  2. *移除 `.pin` 後，`ColdInstallerLockManager` 同進程共享→獨占升級會不會死鎖？* 解法：同進程升級使用單檔 `FileLock.upgrade_to_exclusive()` 與記憶體 `leases` 字典協調，完全不依賴 `.pin` / `.owner.json`。
  3. *移除 `StepFlight` 會不會影響 `background_only=True` 或前景轉背景優先權提升？* 解法：`background_only=True` 走 `WorkspaceDaemon._deferred_ev_queue`，與 `StepFlight` 無關；`PriorityHandle` 與 `SERIALIZE` 排隊者優先權提升邏輯保留於 `ResourceCoordinator`。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/sub_module_design/execution/{daemon,rpc,runtime,lifecycle,event}.md` | Modify | 移除交棒、`COALESCE`/`StepFlight`、`CoordinatorPort`、`.pin` 規格，對齊停機重啟與三模式並發契約 |
| **專題手冊** | `core_v2/sub_module_design/filesystem/fs.md`、`surface/{sdk,composition_and_bootstrap}.md` | Modify | 移除 `CrossProcessLockPaths`、`COALESCE` 與 `handoff` 介面記述 |
| **設計決策** | `plans/2026_12_12_1032_core_v2_skeleton_slimming_umbrella/umbrella_overview.md` | Modify | 結案時更新 Milestone 3 與淨減行數 |
| **微觀註解** | 受影響 `.py` 源碼檔案 Docstrings | Modify | 同步更新模組頂部職責邊界與簽名註解 |
| **發布日誌** | `CHANGELOG.md` | Modify | P07 結案時補錄 `sub_03` 瘦身摘要 |

- **決策定稿**：**[P04:DR-01]** 先通過 Pre-Code Blind Spec Audit 核對 `P00` / `P01-05_auto.md` 與全倉所有呼叫端後再動刀源碼。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：移除 `filesystem/fs/{lock.py,__init__.py}` 三件式 `.pin`/`.owner.json` 原語與未用匯入
- [x] **TASK-02**：精簡 `execution/rpc/{channel.py,__init__.py}`（拔除交棒輪詢、`_drop_unsent_call_start_locked` 與 `_OutboundFrameItem.call_start_sid`）
- [x] **TASK-03**：精簡 `execution/daemon/service.py`（拔除 `handoff_lease.json`、`self_restart_argv`、`core_sig_cache.json`、RPC `coalesced`，改純記憶體內容 SHA-256 快照與安全停機退出）
- [x] **TASK-04**：移除 `execution/runtime/{contracts,coordinator,gates,dispatcher,step_host,module_slot,worker_entry,wire,__init__}.py`、`lifecycle/engine.py` 之 `COALESCE`/`StepFlight`/`CoordinatorPort`/`COMPUTE_EQUIV` 與跨進程 `.pin`/`.chain` 鏈路，補齊 `turn_session.py`/`step_host.py`/`dispatcher.py` 非 core Step 5 `draining_exempt` 交接保護，並同步 `core_v2/yscb.py`、`surface/cli/entrypoint.py`、`surface/bootstrap/{factory,system_module}.py`
- [x] **TASK-05**：同步更新 `core_v2/sub_module_design/`（含 `lifecycle.md`/`event.md`）活規格與 `core_v2/tests/`（含 `_boot.py`）測試集，通過全套雙模回歸測試
- [x] **TASK-DOC**：確認所有受影響檔案 Docstrings、活規格與 `P06_test_plan.md` 100% 對齊

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-03 / TASK-04 | Minor | `surface_cli_e2e` 驗證 failed `@on_migrate` rollback 時，`_reconcile_materialized_modules_from_mirror` 會重物化 `.modules/core` 導致 `mtime_ns` 與 `manifest.json` 預設欄位（`schema_version: 2`、`dependencies: {}`）變動而誤判 `core_mutated=True` 停機。改於 `service.py` 採用純記憶體內容 SHA-256（含 `manifest.json` 預設欄位正規化）且 `system_module.py` 去 `st_mtime_ns` 並做相同正規化，零磁碟快取且徹底消除誤報。 | 已同步更新 `daemon.md` 與 FR-03 |
| TASK-04 | Minor | 拔除 `COALESCE` `StepFlight.post_step` 後，`runtime_daemon` 揭露非 `COALESCE` 回合在 Step 4→5 與多波事件間隙無 `draining_exempt` 保護，遭 `try_quiesce_global(leased=True)` 搶先靜止導致 Wave 2 訂閱者死鎖。於 `turn_session.py`、`step_host.py`、`dispatcher.py` 補齊非 core Step 5 `draining_exempt` 交接與防洩漏釋放。 | 已於雙模 `runtime_daemon` 驗證通過 |
| TASK-05 | Trivial | 實查確認 `surface/sdk.md`、`test_metadata_packaging.py`（命中為快照 `coalesce_window_sec`）與 `test_gate0.py` 無需異動。 | 免動並註記 |
