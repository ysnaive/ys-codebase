# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_10_wave_c_aw_dev_perf_and_benchmarks  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | E2E 測試 | `aw release` 來源指紋零 I/O 短路（二次重跑 `written=0` 且不重寫 manifest）、刪檔自癒、同長竄改自癒、來源異動失效與 `--force` | FR-01, EC-01, NFR-01 | `test_compiler_and_releaser.py::test_release_source_fingerprint_short_circuit_and_self_heal` |
| **FT-02** | 單元測試 | `begin_region_cache_scope()` 單次 `plan check` 內去重相同 Markdown 之 `ast.query_regions` 呼叫，以及 `plan search` `plan_filter` 與預篩 | FR-02, FR-03, EC-03 | `test_plan_engine_and_backlog.py::test_region_cache_scope_deduplicates_ast_queries` |
| **FT-03** | 單元/整合 | `dev` 高速沙盒複製、零子行程輕量 `.venv` 投影、`OSError` 安全回退與 `safe_rmtree_sandbox` 不傷宿主 `.venv` 目標 | FR-04, EC-02 | `test_testing_kit.py::test_fast_shadow_venv_and_safe_rmtree_preserve_host_target` + `test_runner.py` |
| **FT-04** | 單元測試 | `dev check` 忽略目錄先剪枝不遞迴與 `packages_distributions()` 直譯器級快取 | FR-05 | `test_checker.py::test_pruned_walk_and_cached_packages_distributions` |
| **RT-01** | 全棧回歸 | 6 模組 `dev check --all --strict`、`verify_repo_meta.py` 2/2、`dev` 61/61、`agents-workflow` 24/24+1 E2E、`agents-workflow-coding` 6/6、`core` 架構 9/9、全棧熱部署與 `core_v2/` 實機冒煙 + Pre-UX 盲審 | FR-06, NFR-01, NFR-02 | 全棧檢核與回歸指令（詳見 §2） |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `test_release_source_fingerprint_short_circuit_and_self_heal` PASS（62.2s）；`core_v2/` 實機 `aw release --force` (`9.6s`, `written=73`) → 二次 `aw release` (`1.2s`, `written=0`) | 2026-12-22 11:44 |
| **FT-02** | `Passed` | `dev test agents-workflow --no-check` 24/24 PASS（含 `test_region_cache_scope_deduplicates_ast_queries`），0 ResourceWarning | 2026-12-22 11:41 |
| **FT-03** | `Passed` | `dev test dev --no-check` 61/61 PASS（含零子行程 `.venv` 投影、回退與 `safe_rmtree_sandbox`），0 ResourceWarning | 2026-12-22 11:41 |
| **FT-04** | `Passed` | `test_pruned_walk_and_cached_packages_distributions` PASS；`dev check --all --strict` 6/6 PASS（0 fails, 0 warns） | 2026-12-22 11:54 |
| **RT-01** | `Passed` | `verify_repo_meta.py` 2/2 PASS、`agents-workflow-coding --all-scopes` 6/6 PASS、`core` `test_core_architecture` 9/9 PASS、`kdb` 8/8 PASS（6.1s）；Pre-UX 盲審（`6ca38f96`）攔截之 3 項缺陷已全數修補並重驗通過 | 2026-12-22 11:55 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 請開發者於 Windows 原生 NTFS 環境執行全棧 6 模組最終統一回歸（`dev check --all --strict`、`verify_repo_meta.py`、`dev test core/dev/ast/agents-workflow/agents-workflow-coding/knowledge-db --all-scopes --no-build --no-check`），確認 `sub_08~sub_10` 全部通過並簽核 `[測試通過]` | `[測試通過]` | Windows 全棧實機：`core` 80/80、`dev` 61/61、`ast` 36/36、`aw-coding` 6/6 全綠；修補 Windows 唯讀檔 `chmod(0o644)` 與 `kdb` `scan_spaces=True` 後，`aw`（31/31）與 `kdb`（21/21）補測全數 PASS，0 ResourceWarning |
