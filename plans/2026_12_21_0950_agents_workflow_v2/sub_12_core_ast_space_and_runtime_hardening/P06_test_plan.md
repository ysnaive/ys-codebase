# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 與 AST 2.0 零預設空間收斂與運行時 P0 真蟲加固  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元 / 整合測試 | `ast` 零預設空間收斂（無 `contributes/core.json`、`AstConfig().default_spaces == ()`、`AstContributesSpec().spaces == ()`、零空間 `status`/`sync`/`find` 不建空 DB 且 L0 `outline` 正常） | FR-01, EC-01 | `dev test ast -k test_zero_shadowing` / `test_ast_status_runs_in_tier1_sandbox` |
| **FT-02** | 單元測試 | `core/workspace` 預設 `watch=False` 與空間代數守門 | FR-02 | `core/tests/test_vfs_storage_space.py::test_space_algebra_pruning_and_dynamic_gitignore` + 直接斷言 |
| **FT-03** | 單元測試 | `sync_index(..., skip_scan=True)` 零呼叫 `ctx.spaces.scan` 防因果閉環，與 `cancel_token` 合作取消立即拋出 `TASK_PREEMPTED` | FR-03, FR-05, EC-03 | `dev test ast -k test_sync_skip_scan_and_cooperative_cancel` |
| **FT-04** | 整合測試 | 空庫大倉（`7 > auto_sync_max_dirty_files`）前景查詢不阻塞不建 DB、立即回傳 `is_stale=True` 與 `--sync` 顯式追平 | FR-04, EC-02 | `dev test ast -k test_cold_large_dirty_nonblocking_returns_stale_until_explicit_sync` |
| **RT-01** | 靜態 / E2E 回歸 | `dev check --all --strict` 5/5、`ast` 12 子命令 E2E、`core_v2` 艙內 `ast sync` 僅索引 `project/module_source`、`verify_repo_meta.py` 2/2 與支柱三 Pre-UX 盲審 | NFR-01 | `dev check --all --strict` / `dev test ast -k test_cli_12_subcommands` / `verify_repo_meta.py` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `test_zero_shadowing_zero_lang_branching_and_docs_present` (1/1) 與 `test_ast_status_runs_in_tier1_sandbox` (1/1) 全綠 | 2026-12-21 |
| **FT-02** | `Passed` | Windows 原生 `dev test core` 77/78 後修正 `SpaceRegistry` AST 規則（抽離 `_ActiveSpaceRegistries`），重編安裝 `core@build` 複測 `test_core_kernel_ast_and_internal_dag` (1/1 PASS)，合計 78/78 全綠 | 2026-12-22 |
| **FT-03** | `Passed` | `test_sync_skip_scan_and_cooperative_cancel` (1/1) PASS，`skip_scan=True` 0 次 `scan` 呼叫且取消立即拋 `TASK_PREEMPTED` | 2026-12-21 |
| **FT-04** | `Passed` | `test_cold_large_dirty_nonblocking_returns_stale_until_explicit_sync` (1/1) PASS（7 檔空庫回 `stale=True, gen=0` 且無空 DB，`--sync` 後 1/1 命中） | 2026-12-21 |
| **RT-01** | `Passed` | `dev check --all --strict` 5/5 (0 fails/warns)、`test_cli_12_subcommands_json_purity_and_exit_codes` (1/1)、`core_v2 ast sync` 153 檔僅索引 `project/module_source` (`stale=False`)、`verify_repo_meta.py` 2/2、支柱三盲審 (`6a060118`) `REVIEW_STATUS: PASSED` | 2026-12-21 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 於 Windows 原生 NTFS 執行 `core` 與 `ast --all-scopes` 全量 `dev test` 確認零 SIGBUS 全綠（`core_v2` 艙已完成安裝與 `Daemon: offline`） | `[測試通過]` | Windows 實測 `core` 77/78 + 修正 `registry.py` 重編安裝 (`snap_20261222T040145405125Z_0036`) 複測 1/1 PASS；`ast --all-scopes` 31/32 + 補隔離沙盒複測 1/1 PASS（2026-12-22） |
