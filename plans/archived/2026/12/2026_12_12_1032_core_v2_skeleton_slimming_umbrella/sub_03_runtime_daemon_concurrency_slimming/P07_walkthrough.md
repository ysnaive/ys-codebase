# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Core 2.0 執行引擎、Daemon 與併發狀態機瘦身 (sub_03)  
> 建立日期：2026-12-12  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：依 `Honest-but-Buggy` 基準完成 Core 2.0 第 3 刀瘦身，全倉 34 檔（`+572 / -3,185`）**淨減 2,613 行**（`sub_01`~`sub_03` 累計淨減 **10,802 行**）：
  - **DR-01（移除 `COALESCE` 與 `StepFlight`）**：移除 `ConcurrencyMode.COALESCE`、`StepFlight`、`FlightCallerRegistration`、`CoordinatorPort`、`COMPUTE_EQUIV`/`WorkerEquivReply` 與 `coalesced` 欄位（保留 `PARALLEL`/`SERIALIZE`/`PREEMPT`、`PriorityHandle`、`SharedCancelGroup` 與公開 SDK `@task(..., equivalence_fn=...)` 凍結簽名）；同步補齊非 `core` 回合 Step 5 `draining_exempt` 交接保護。
  - **DR-02（Daemon `core` 異動安全停機 + 純記憶體快照）**：移除 `handoff_lease.json`、`self_restart_argv`、`_spawn_handoff_successor`、`DaemonStopControl.core_handoff` 與 `core_sig_cache.json` 磁碟快取；改以純記憶體內容 SHA-256（含 `manifest.json` 預設欄位正規化防回滾誤報）偵測 `core` 異動，回報 `restart_required: True` 後安全排空停機，由下次請求 `auto_spawn` 拉起新版。
  - **DR-03（移除跨進程三件式 `.pin` 借鎖）**：移除 `filesystem/fs/lock.py` 之 `CrossProcessLockPaths` 與 `.pin`/`.owner.json` 借鎖原語及 `coordinator.py`/`.chain.lock` 跨進程借鎖分支，保留單檔 `FileLock`、同進程 `SERIALIZE -> SERIALIZE` 重入與 `ColdInstallerLockManager` 同進程升降級。
  - **DR-04（收斂 `rpc/channel.py`）**：移除交棒輪詢輔助與 `_drop_unsent_call_start_locked`，保留雙向多工、`close_when_idle`、`PING/PONG` 與 `PersistentRpcSession` 經 `on_reconnect_wait` 重連。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/filesystem/fs/{lock,__init__}.py` | Modify | 移除跨進程 `.pin`/`.owner.json` 借鎖原語與匯出（`-154` 淨行） |
| `core_v2/source/core/core/execution/rpc/{channel,__init__}.py` | Modify | 移除交棒輪詢、`_drop_unsent_call_start_locked` 與 `call_start_sid`（`-123` 淨行） |
| `core_v2/source/core/core/execution/daemon/service.py` | Modify | 移除 `handoff_lease.json`/`self_restart_argv`/`core_sig_cache.json`，改純記憶體 SHA-256 快照與安全停機退出（`-219` 淨行） |
| `core_v2/source/core/core/execution/runtime/{contracts,coordinator,gates,dispatcher,step_host,turn_session,module_slot,worker_entry,wire,__init__}.py`、`execution/lifecycle/engine.py` | Modify | 移除 `COALESCE`/`StepFlight`/`CoordinatorPort`/`COMPUTE_EQUIV`/`.pin`/`.chain` 並補齊 Step 5 `draining_exempt` 交接（`-1,383` 淨行） |
| `core_v2/yscb.py`、`surface/cli/entrypoint.py`、`surface/bootstrap/{factory,system_module}.py` | Modify | 移除 `core_handoff`/`coalesced`/`self_restart_argv`，對齊 `core_restart`、`restart_required` 與 `manifest.json` 語意正規化指紋（`-32` 淨行） |
| `core_v2/sub_module_design/{filesystem/fs,execution/{daemon,rpc,runtime,lifecycle,event},surface/composition_and_bootstrap}.md` | Modify | 1:1 同步 7 份 Active Living Specs |
| `core_v2/tests/{_boot,_harness,test_foundation_fs,test_runtime_daemon,test_surface_sdk,test_surface_cli_e2e,test_rc_e2e}.py` | Modify | 移除廢棄交棒/`COALESCE`/`.pin` 測試並驗證安全停機 + `auto_spawn`、單檔鎖與同進程重入 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：`100%`（`FT-01` ~ `FT-08` 全數 `Passed`，雙模 `-B` 與 `-O -B` 均為 `0 ResourceWarning` / `0 SyntaxWarning`）：
  - `gate0`：`-B` (51.09s) / `-O -B` (48.80s)
  - `unplug`（15 階段物理拔除）：`-O -B` (17.08s)
  - `foundation_fs`：`-B` (3.36s) / `-O -B` (3.12s)
  - `vfs_storage_space` (18.09s) & `metadata_packaging` (51.14s)
  - `runtime_daemon`：`-B` (39.94s) / `-O -B` (55.34s)
  - `surface_sdk`：`-B` (11.50s) / `-O -B` (12.66s)
  - `surface_cli_e2e`：`-B` (661.72s)
  - `rc_e2e`（`RC-01`~`RC-08`）：`-B` (101.09s)
- **獨立盲眼審查**：Pre-UX Blind Audit 覆核通過（`REVIEW_STATUS: PASSED`）。
- **實機 UX / 人工驗證**：`UX-01` 依開發者指示標定為 `[跳過/免測]`。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md`、`plans/2026_12_12_1032_core_v2_skeleton_slimming_umbrella/umbrella_overview.md` | 已完成 | 補錄 `sub_03` 瘦身亮點與里程碑 3 完成狀態 |
| **中觀 (Meso)** | `core_v2/sub_module_design/execution/{daemon,rpc,runtime,lifecycle,event}.md` | 已完成 | 1:1 同步停機重啟、三模式併發與單檔鎖規格（1.x `docs/` 依範疇免更） |
| **中觀 (Meso)** | `core_v2/sub_module_design/{filesystem/fs,surface/composition_and_bootstrap}.md` | 已完成 | 移除 `.pin` 三件式鎖與 `handoff` 控制面記述 |
| **中觀 (Meso)** | `docs/*/DESIGN_NOTES.md` | 免更 | 本案屬 Core 2.0 內部瘦身，不涉及 1.x `docs/` |
| **微觀 (Micro)** | 受影響 `.py` 模組與方法 Docstrings | 已完成 | 經 `gate0` 與 Pre-UX Blind Audit 逐處覆核無過時敘述 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack；全量掃描已移除符號 0 殘留。
- [x] **測試完整覆蓋**：全 9 大驗證套件於 `-B`/`-O -B` 100% 通過，無跳過或被破壞之斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
refactor(core-v2): slim runtime concurrency, daemon shutdown, rpc channel, and single-file locks (sub_03)

- Remove ConcurrencyMode.COALESCE, StepFlight, FlightCallerRegistration, CoordinatorPort, and internal COMPUTE_EQUIV pipeline (preserving PARALLEL/SERIALIZE/PREEMPT, PriorityHandle, SharedCancelGroup, and frozen public SDK equivalence_fn signature)
- Add non-core Step 5 draining_exempt handoff across turn_session/step_host/dispatcher to prevent leased QUIESCE deadlock during multi-wave event cascades
- Replace Daemon self-restart handoff_lease.json and core_sig_cache.json with clean safe shutdown + auto_spawn restart_required contract and pure in-memory canonical SHA-256 core tree diff
- Remove 3-file cross-process .pin/.owner.json borrow locks and .chain.lock branches while preserving single-file FileLock, same-process SERIALIZE reentrancy, and ColdInstallerLockManager upgrades
- Sync 7 Living Specs and test suites (-2,613 net LOC across 34 files); verified gate0/unplug/foundation_fs/vfs_storage_space/metadata_packaging/runtime_daemon/surface_sdk/surface_cli_e2e/rc_e2e with 0 ResourceWarning
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：已實機執行 `python yscb.py agents-workflow plan verify 2026_12_12_1032_core_v2_skeleton_slimming_umbrella/sub_03_runtime_daemon_concurrency_slimming` 驗證 100% Passed。
