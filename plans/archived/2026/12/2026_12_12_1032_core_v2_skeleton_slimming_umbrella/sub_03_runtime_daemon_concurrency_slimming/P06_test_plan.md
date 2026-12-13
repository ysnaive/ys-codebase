# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 執行引擎、Daemon 與併發狀態機瘦身 (sub_03)  
> 建立日期：2026-12-12  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 靜態架構守門 | 驗證允許清單 DAG、Living-Spec 1:1 對齊、零死匯入/死屬性/未用區域變數、零 `Any`/`print`/`getattr` 與雙模 AST 審查 | NFR-01, NFR-03 | `python -B core_v2/verify_execution_live.py --suite gate0` 及 `-O -B` |
| **FT-02** | 物理拔除驗證 | 15 階段由上而下物理拔除 Domain 6→2 確認零反向耦合與獨立合約成立 | NFR-01, NFR-02 | `python -O -B core_v2/verify_execution_live.py --suite unplug` |
| **FT-03** | 基礎設施與 RPC 領域測試 | 驗證單檔 `FileLock`（已移除 `.pin` 三件式鎖）、`MultiplexedChannel` 雙向多工、`CANCEL` 幀結算與 `PersistentRpcSession` 經 `on_reconnect_wait` 重連 | FR-04, FR-05, EC-04, EC-05, NFR-02 | `python -B core_v2/verify_execution_live.py --suite foundation_fs` 及 `-O -B` |
| **FT-04** | 執行引擎與 Daemon 領域測試 | 驗證三模式（`PARALLEL`/`SERIALIZE`/`PREEMPT`）、`PriorityHandle` 提升、同進程 `SERIALIZE->SERIALIZE` 重入與 `PREEMPT` 攔截、Step 5 `QUIESCE` 排空免死鎖、純記憶體核心快照、`core` 異動回報 `restart_required=True` 安全停機 | FR-01, FR-02, FR-03, FR-04, EC-01, EC-02, NFR-02 | `python -B core_v2/verify_execution_live.py --suite runtime_daemon` 及 `-O -B` |
| **FT-05** | SDK 與冷安裝鎖領域測試 | 驗證公開 SDK `@task(..., equivalence_fn=...)` 凍結簽名相容、`TaskOutcome` 無 `coalesced`、`YscbClient` 斷線重連與 `ColdInstallerLockManager` 同進程升降級 | FR-01, FR-04, EC-03, EC-04, NFR-02 | `python -B core_v2/verify_execution_live.py --suite surface_sdk` 及 `-O -B` |
| **FT-06** | 全域基礎回歸（VFS / Metadata / Packaging） | 確認移除 `.pin` 與瘦身改動對 VFS、Storage、Space、Config、Contributes、ImmutableVenvPool、OfflinePackageEngine 零迴歸 | NFR-02 | `python -B core_v2/verify_execution_live.py --suite vfs_storage_space,metadata_packaging` |
| **FT-07** | CLI / Bootstrap / `yscb.py` 端到端測試 | 驗證 `yscb init -> install -> update -> failed @on_migrate rollback -> hot daemon sync`、`core.daemon.reload` 回報 `restart_required`、無誤報停機與 `--json` 無 `coalesced` 欄位 | FR-01, FR-02, FR-03, EC-02, NFR-02 | `python -B core_v2/verify_execution_live.py --suite surface_cli_e2e` |
| **FT-08** | 跨進程 RC-01~RC-08 實機 E2E | 驗證 10 進程 `AUTO_SPAWN` 風暴、Tier 1 隔離、`PREEMPT`、多工 `CANCEL`、`core` 異動安全停機 + `AUTO_SPAWN` 重啟接續、真 SIGINT LIFO 與冷/熱 `FileLock` 互斥 | FR-02, FR-04, FR-05, EC-02, EC-04, EC-05, NFR-02 | `python -B core_v2/verify_execution_live.py --suite rc_e2e` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `gate0` `-B` (52.94s) 與 `-O -B` (47.31s) 皆 100% 通過，`0 ResourceWarning` | 2026-12-12 |
| **FT-02** | `Passed` | `unplug` `-O -B` 15 階段物理拔除全數通過 (17.08s)，`0 ResourceWarning` | 2026-12-12 |
| **FT-03** | `Passed` | `foundation_fs` `-B` (3.36s) 與 `-O -B` (3.12s) 全數通過，`0 ResourceWarning` | 2026-12-12 |
| **FT-04** | `Passed` | `runtime_daemon` `-B` (39.94s) 與 `-O -B` (55.34s) 全數通過，`0 ResourceWarning`（含修復 Step 5 `draining_exempt` 交接死鎖） | 2026-12-12 |
| **FT-05** | `Passed` | `surface_sdk` `-B` (11.50s) 與 `-O -B` (12.66s) 全數通過，`0 ResourceWarning` | 2026-12-12 |
| **FT-06** | `Passed` | `vfs_storage_space` (18.09s) 與 `metadata_packaging` (51.14s) 全數通過，`0 ResourceWarning` | 2026-12-12 |
| **FT-07** | `Passed` | `surface_cli_e2e` `-B` 全數通過 (661.72s)，`0 ResourceWarning`（含修復 rollback `manifest.json` 預設欄位正規化誤判 `core_mutated`） | 2026-12-12 |
| **FT-08** | `Passed` | `rc_e2e` (`RC-01`~`RC-08`) `-B` 全數通過 (101.09s)，`0 ResourceWarning` | 2026-12-12 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 檢視 `sub_03` 瘦身結果（淨減約 2,600 行、保留 `PARALLEL/SERIALIZE/PREEMPT`、Daemon `core` 異動安全停機 + `auto_spawn`、單檔 `FileLock` 與全套雙模回歸通過）並決定是否驗收結案 | `[跳過/免測]` | 開發者指示免測結案 |
