# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 執行引擎、Daemon 與併發狀態機瘦身 (sub_03)  
> 建立日期：2026-12-12  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：開啟 `sub_03_runtime_daemon_concurrency_slimming`，確認 3 項瘦身決策並執行 `/auto`。
- **核心目標**：依 `Honest-but-Buggy` 基準大幅降低 `core_v2/source/core/core/execution/{daemon,rpc,runtime}` 與 `filesystem/fs/lock.py` 之併發與交棒狀態機認知負擔，完整保留業務骨架（`PARALLEL`/`SERIALIZE`/`PREEMPT`、雙向多工 RPC、Idle TTL、`@periodic`、`@on_event(..., background_only=True)`、同進程 `SERIALIZE -> SERIALIZE` 重入與單檔 `FileLock`）。
- **既有組件復用與查重 (Reuse Discovery)**：
  - `SingleFlightDaemonSpawner` + CLI `auto_spawn` 與 `PersistentRpcSession` 之 `on_reconnect_wait` 既有機制即可承接 `core` 異動後之重新拉起，無需額外維護 `handoff_lease.json` 雙進程交棒狀態機。
  - 同進程 `SERIALIZE -> SERIALIZE` 重入已由記憶體 `HolderIdentity` 與 `ColdInstallerLockManager.leases` 完整支撐，無需 `.pin` + `.owner.json` 三件式跨進程借鎖。
- **邊界排除 (Explicitly Excluded)**：
  - 不改動 `surface/bootstrap/factory.py` 重構去重與 `foundation/{primitives,codec,profiler}.py` 瘦身（歸 `sub_04`；僅同步 `factory.py` / `system_module.py` 中對 `core_handoff` / `need_handoff` 之呼叫介面）。
  - 不動 1.x 主線（`ys_codebase/source/**`、`docs/**`、`.vscode/settings.json`）。
  - 不破壞 `MultiplexedChannel` 雙向多工核心骨架、`close_when_idle`、`flush_inbound_controls`、`PING/PONG`、`was_accepted` 契約、Daemon Idle TTL、`@periodic`、`@on_event(..., background_only=True)`、以及跨工作區隔離。
- **架構影響範圍**：
  - `core_v2/source/core/core/execution/daemon/service.py`
  - `core_v2/source/core/core/execution/rpc/{channel.py,__init__.py}`
  - `core_v2/source/core/core/execution/runtime/{contracts.py,coordinator.py,dispatcher.py,gates.py,step_host.py,__init__.py}`
  - `core_v2/source/core/core/execution/lifecycle/engine.py`
  - `core_v2/source/core/core/filesystem/fs/{lock.py,__init__.py}`
  - `core_v2/source/core/core/surface/bootstrap/{factory.py,system_module.py}`
  - `core_v2/sub_module_design/execution/{daemon.md,rpc.md,runtime.md}`、`core_v2/sub_module_design/filesystem/fs.md`、`core_v2/sub_module_design/surface/{sdk.md,composition_and_bootstrap.md}`
  - `core_v2/tests/` 對應測試套件

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 移除 `ConcurrencyMode.COALESCE` 與整套 `StepFlight` 單飛狀態機**：全倉 0 個真實業務 Task 使用 `COALESCE`，趁下游尚未移植直接移除 `ConcurrencyMode.COALESCE`、`StepFlight`、`FlightCallerRegistration`、`compute_coalesce_context_suffix`、`coalesce_participant_count`、`TaskOutcome.coalesced`（與內部 `StepExecutionResult.coalesced` / `WorkerCallbackReply.coalesced` / RPC `coalesced` 欄位）；保留 `PARALLEL`、`SERIALIZE`、`PREEMPT`。
- **[P00:DR-02] Daemon `core` 異動改採安全停機退出 + `auto_spawn` 拉起，並簡化核心樹快照**：拔除 `handoff_lease.json`、`self_restart_argv`、`_spawn_handoff_successor`、`DaemonStopControl.core_handoff`、`build_handoff_lease_dict`、`read_active_handoff_boot_id`、`wait_for_handoff_daemon_endpoint`；偵測到 `core` 變更（或顯式重載 `core`）時直接排空安全停機並清除 `daemon.json` 釋放 `daemon.lock`，由下次 CLI/SDK 呼叫透過既有 `auto_spawn` 自動拉起新版。同步將 `core_sig_cache.json`（磁碟持久化 SHA-256 + 20ms racy-clean 視窗）簡化為純記憶體 `(rel_path, mtime_ns, size)` 快照比對。
- **[P00:DR-03] 拔除三件式跨進程 `.pin` 借鎖原語，保留同進程重入與單檔 `FileLock`**：移除 `filesystem/fs/lock.py` 之 `CrossProcessLockPaths`、`read_live_owner_dict`、`write_cross_proc_owner_json`、`acquire_verified_cross_proc_pin`、`unlink_owner_under_pin`、`_spawn_deferred_owner_unlink`，並移除 `coordinator.py` 與 `gates.py` 之跨進程 `.pin` 借鎖重入分支；完整保留同進程 `SERIALIZE -> SERIALIZE` 記憶體呼叫棧重入、單檔 `FileLock`（`res_<hash>.lock`、`installer.lock`）與 `ColdInstallerLockManager` 同進程共享/獨占升降級。
- **[P00:DR-04] `rpc/channel.py` 保留雙向多工主骨架、僅收斂交棒輪詢與微觀競態**：保留 `MultiplexedChannel` 雙向收發、控制流優先佇列、`close_when_idle`、`flush_inbound_controls`、`PING/PONG` 與 `PersistentRpcSession` 之 `was_accepted=False` 經 `on_reconnect_wait` 重連；移除 `handoff_lease.json` 輪詢與 `_drop_unsent_call_start_locked` 中段抽刪佇列幀微觀特例。

---

## 3. 開放議題與確認紀錄

- 開發者於 2026-12-12 確認方案 1A、2、3 全部採納並啟動 `/auto`。
