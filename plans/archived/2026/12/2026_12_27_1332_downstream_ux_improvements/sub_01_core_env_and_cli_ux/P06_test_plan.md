# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元＋整合測試（新增） | 驗證 `core/contributes/core.json` `core.restore_default` 放行 `restore`／`restore --offline` 並拒絕高危旗標；未知指令回傳退出碼 `3` 且命中缺模組時於人機雙軌帶 `python yscb.py restore` 修復指引；`_render_human_outcome` 將事件／清理診斷印至 `stderr`；`status`/`daemon status` 渲染壞 `.venv`、`spawn_reaping_paused`、`degraded_modules` 與 `background_error_count`。 | FR-01, FR-03, FR-04 | `yscb/source/core/tests/test_surface_cli_e2e_core_b.py::TestSurfaceCliE2ECoreB.test_downstream_ux_restore_default_drift_and_diagnostics` |
| **FT-02** | 單元測試（新增） | 驗證 `yscb.py` 印記寫入、3-stat TTL 快路徑命中、TTL 過期／漂移委派 `restore` 且 `stdout` 重導至 `stderr` 保衛 `--json` 純淨、豁免指令不觸發、以及組態損毀 Fail-Closed 關閉自動還原。 | FR-02, EC-01 | `yscb/source/core/tests/test_surface_cli_e2e_launcher.py::TestSurfaceCliE2ELauncher.test_lazy_env_verify_stamp_and_auto_restore` |
| **FT-03** | 單元測試（新增） | 驗證 `inspect_spawn_probe` 純唯讀不遞增 `reaped_count` 並準確回報熔斷態；驗證 `WorkspaceDaemon` 離線同步雜湊快取於首次含檔開機與離線異動回 `True`、無異動重啟回 `False`。 | FR-04, FR-05 | `yscb/source/core/tests/test_runtime_daemon_a.py::TestRuntimeDaemonPartA.test_inspect_spawn_probe_readonly_and_offline_boot_catchup` |
| **ET-01** | 規格對齊回歸（修改） | 驗證未知命令與未知子命令統一拋 `TASK_NOT_FOUND` 並回傳退出碼 `3`（對齊 `docs/core/spec.md` §1.3）。 | FR-03 | `yscb/source/core/tests/_cli_e2e_suite.py` (`L472`, `L487`, `L4377`) |
| **RT-01** | 子系統全量回歸＋靜態守門 | `core` 19 支測試套件（含 `test_launcher_audit` 與全 E2E）與嚴格靜態合規檢查、`docs/core/` 知識庫靜態檢核。 | NFR-01 | `python yscb.py dev check core --strict --cold`、`python yscb.py dev test core --all-scopes -j 2 --cold`、`python yscb.py kdb docs check docs/core --strict --cold` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `test_downstream_ux_restore_default_drift_and_diagnostics` 通過（含正負向白名單、退出碼 `3`、`--json` 零 stderr、診斷輸出與狀態渲染）。 | 2026-12-27 15:06 |
| **FT-02** | Passed | `test_lazy_env_verify_stamp_and_auto_restore` 通過（含 3-stat 快路徑、TTL 過期觸發、`stdout->stderr` 隔離、豁免指令與損毀 Fail-Closed）。 | 2026-12-27 15:06 |
| **FT-03** | Passed | `test_inspect_spawn_probe_readonly_and_offline_boot_catchup` 通過。 | 2026-12-27 15:14 |
| **ET-01** | Passed | `test_zero_import_help_and_parser` 與 `test_surface_convergence_regressions` 全數通過。 | 2026-12-27 15:14 |
| **RT-01** | Passed | `dev check core --strict` PASS (`files=140, fails=0, warns=0`)；`dev test core --all-scopes -j 2 --cold` PASS (`passed=171, failed=0, errors=0, skipped=0`, 0 `ResourceWarning`)；`kdb docs check docs/core --strict` PASS。 | 2026-12-27 15:18 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：實機驗證 `core@build` 熱部署與下游啟動／狀態／離線補追行為 [跳過/免測]（依母計畫 `batch_blueprint.md` §3 已簽核之中繼子計畫停靠豁免授權，統一收斂至 `aw.batch-review` 總驗收）
