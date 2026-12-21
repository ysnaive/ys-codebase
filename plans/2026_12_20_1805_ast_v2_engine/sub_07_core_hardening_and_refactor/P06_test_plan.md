# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 下游解鎖、運行時加固與結構純化 (`sub_07_core_hardening_and_refactor`)  
> 建立日期：2026-12-21  
> 所屬主計畫：`2026_12_20_1805_ast_v2_engine`  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試 | Gate 0 同檔友元規則、9 處 `WeakKeyDict` 移除、Domain 3 後門清零與上帝檔 12 檔拆分全綠 | FR-01, FR-02, FR-03, NFR-01, NFR-02 | `python3 -O -B -W error::ResourceWarning core_v2/yscb.py dev test core --no-check -k test_core_architecture` |
| **FT-02** | 整合測試 | SQLite FTS5 `data_version` 建表/寫入/`bm25` 檢索與 `SpaceScanner.patch_paths` 零 `scandir` 增量修補 | FR-04, FR-07 | `test_vfs_storage_space::test_task04_fts5_and_incremental_patch_paths` |
| **FT-03** | 單元測試 | Config 僅遮蔽機敏鍵、Schema defaults 墊底與 OS BCP-47 語系偵測 | FR-05, EC-01 | `test_metadata_packaging::test_task04_secret_only_redaction_schema_defaults_and_os_locale` |
| **FT-04** | 整合測試 | 聯集空間與 `config://` 可見性、跨空間 `space.scan`、`core_subprocess` 契約編譯、`--ttl` 與 `BOOTSTRAP_PROTOCOL_VERSION` 檢查 | FR-06, FR-09, EC-04 | `test_surface_sdk::{test_a3_a4_*,test_c1_*,test_p1_*}` |
| **FT-05** | 整合測試 | Watcher 1.0s 輪詢與前景讓步、`spawn_probe.json` 連續回收攔截與 `WorkerMemoryHealthMonitor` 原子空閒回收不重設 Idle TTL | FR-07, FR-08, EC-02, EC-03 | `test_runtime_daemon_b::test_watcher_yield_spawn_probe_and_worker_memory_monitor` |
| **RT-01** | 活規格與實機 | `verify_repo_meta.py` 活規格 1:1 校驗與 `core_v2/` 實機 `dev build core --no-check` → `install core@build --force` | NFR-01, NFR-02 | `python3 -O -B core_v2/_meta/verify_repo_meta.py` & `core_v2/yscb.py install core@build --force` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `core_v2/` 實機執行 `test_core_architecture` 9/9 PASS（24.8s, 0 ResourceWarning）；12 個 bootstrap 子檔全數 `<= 1,488` 行 | 2026-12-21 |
| **FT-02** | `Passed` | `test_task04_fts5_and_incremental_patch_paths` 與核心 FS/Space 回歸全過（0 ResourceWarning） | 2026-12-21 |
| **FT-03** | `Passed` | `test_metadata_packaging` 20/20 PASS（0 ResourceWarning） | 2026-12-21 |
| **FT-04** | `Passed` | `test_surface_sdk` 19/19 PASS + `test_unplug` 15/15 PASS + `test_foundation_fs` 13/13 PASS（0 ResourceWarning） | 2026-12-21 |
| **FT-05** | `Passed` | `test_watcher_poll_interval_and_env_lease_di` 與 `test_watcher_yield_spawn_probe_and_worker_memory_monitor` 全過 | 2026-12-21 |
| **RT-01** | `Passed` | `verify_repo_meta.py` 全綠；`core_v2/` 實機 `dev build core` → `install core@build` → 二次 `dev build core`（走新 `core_subprocess`）與 `daemon start -h` 全綠 | 2026-12-21 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows 原生 NTFS 環境執行 `dev build core` → `install core@build --force` → `dev test core`（統一於 `sub_09 P06` 總驗收） | `[跳過/免測]` | 依開發者特別授權連續推進至 `sub_09` 統一進行 Windows 端實機總驗收 |
