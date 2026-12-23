# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_08_wave_a_core_and_ast_perf  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元/整合 | `HotWorkerPool._ensure_worker` 一致 `sdk_catalog` 指紋、熱 RPC 零重複 SHA-256 及 epoch 驅動重載 | FR-01, EC-04 | `test_foundation_fs.py::test_watcher_dir_pruner_and_worker_pool_hot_fast_path` |
| **FT-02** | 整合/架構 | `ModuleDatabase` `cached_statements=128` 隔離守門、`cache_size=-32768`、`schema_version` 快取、DDL-only 檢查與可信 RPC 幀 | FR-02, NFR-02 | `test_vfs_storage_space.py::test_storage_and_space_performance_invariants` + `test_core_architecture.py` |
| **FT-03** | 單元/整合 | `PollingDirectoryWatcher` 零硬編碼預設過濾 + `SpaceRegistry.is_watch_dir_pruned`（含 `control_roots`）剪枝、`SpaceRegistry.iter_raw_files` 0 雜湊、`SpaceScanner` 0 異動 Merkle 復用與 `_patch_paths_locked` 交集短路 | FR-03, EC-03 | `test_foundation_fs.py` + `test_vfs_storage_space.py` + `test_runtime_daemon_a` |
| **FT-04** | 效能基準 | 1,500 檔 C# 合成專案（14,996 符號、15,000 `using System.*`、48,220 邊、5 層 MRO、20 檔 partial）`run_full_4pass_link` 準確性與 `<5.0s` | FR-04, EC-02, NFR-01 | `test_l1_store_and_linker.py::TestL1StoreAndLinkerPerf.test_large_scale_csharp_like_linker_perf` |
| **ET-01** | 邊界測試 | >1,250 符號 ID 展開 `traverse_edges` 與 `load_body_only_context` 分塊 `IN (<=500)` 零 SQLite 參數上限崩潰 | FR-05, EC-01 | `test_l1_store_and_linker.py::TestL1StoreAndLinkerPerf.test_traverse_and_body_only_over_1000_symbols_chunking` |
| **FT-05** | 單元/等價 | 多態 BFS 覆寫展開、unresolved SQL 下推、單遍 `CstTokenStream` 雜湊與遞迴實作 100% 位元等價 | FR-05, FR-06 | `test_l1_store_and_linker.py::TestL1StoreAndLinkerPerf.test_polymorphic_bfs_unresolved_pushdown_and_cst_hash_parity` |
| **RT-01** | 憲法與回歸 | `dev check core --strict`、`dev check ast --strict`、`core` 架構/守護進程/VFS 回歸與 `ast` L0/連結器回歸 | NFR-02 | `dev check` + `dev test core` + `dev test ast` (`-W error::ResourceWarning`) |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `test_watcher_dir_pruner_and_worker_pool_hot_fast_path` 1/1 PASS，0 ResourceWarning | 2026-12-22 10:48 |
| **FT-02** | `Passed` | `test_core_architecture` 9/9 PASS、`test_vfs_storage_space` 22/22 PASS、`test_runtime_daemon_a` 13/13 PASS | 2026-12-22 10:48 |
| **FT-03** | `Passed` | `test_foundation_fs` 14/14 PASS、`test_surface_sdk` 19/19 PASS、`test_watcher_yield_spawn_probe_and_worker_memory_monitor` PASS | 2026-12-22 10:48 |
| **FT-04** | `Passed` | 1,500 檔 / 14,996 符號 / 48,220 邊實測 **`264.1ms`（0.264s）**，遠優於 5.0s 門檻 | 2026-12-22 10:48 |
| **ET-01** | `Passed` | >1,250 ID 分塊查詢（traverse + `load_body_only_context`）PASS，0 SQLite variable-limit 錯誤 | 2026-12-22 10:48 |
| **FT-05** | `Passed` | 多態 BFS、unresolved SQL 下推與 `CstTokenStream` 雜湊位元等價驗證 PASS | 2026-12-22 10:48 |
| **RT-01** | `Passed` | `dev check core --strict` 0/0、`dev check ast --strict` 0/0、`ast` 20 項邏輯/L0/連結器測試全綠 | 2026-12-22 10:48 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 隨 `sub_10 P06` 統一於 Windows 原生 NTFS 環境執行 `core` + `ast` 全軌道回歸驗證（含 Tier 1 SQLite WAL E2E） | `[測試通過]` | Windows 實機 `core` 80/80（49.2s）、`ast --all-scopes` 36/36（69.7s，2.7× 提速）、`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2 全綠 |
