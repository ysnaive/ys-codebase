# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-30  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增／更新） | `pool.py` `exc.detail.code`、`matrix.py` `not` 循環拒收、`snapshot.py` `KeyboardInterrupt` 透傳、`infill_json_object` 與 `iter_files(..., include_hashes=False)` | FR-01, FR-04, EC-01 | `yscb/source/core/tests/{test_foundation_fs,test_vfs_storage_space,test_metadata_packaging,test_unplug}.py` |
| **FT-02** | 併發與安全測試（新增） | `coordinator` 放鎖晉升、`gates` 鎖序、`run_process` 正常退出不截短管線、`compile_contracts`/`doctor` 跨倉 `ACCESS_DENIED`、`system_access` 保留跨倉 `batch.deleted` | FR-02, FR-03, EC-01 | `yscb/source/core/tests/{test_surface_sdk,_cli_e2e_suite,_runtime_daemon_suite,_rc_e2e_suite}.py` |
| **RT-01** | 全量回歸與相容性 | `core`、`dev` 預設軌回歸、全倉 `dev check --all --strict`、`kdb docs check`、`doctor` 與 16 組移除符號零殘留 | NFR-01 | `python yscb.py dev check --all --strict`、`python yscb.py dev test core -j 2`、`python yscb.py dev test dev -j 2`、`python yscb.py kdb docs check`、`python yscb.py doctor` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 / FT-02** | Passed | `python yscb.py dev test core -j 2` -> `[PASS] core (passed=124, failed=0, errors=0, skipped=0, 19916.6ms)`（含 7 支新增 P0 回歸測試） | 2026-12-30 19:10 |
| **RT-01** | Passed | `dev check --all --strict` 10/10 `[PASS]`；`dev test dev -j 2` 84/84 `[PASS]`；`kdb docs check` 48 份 `errors=0, warns=0`；`doctor` `[OK]`；全倉 617 檔 `ast grep` 16 組舊符號 0 殘留 | 2026-12-30 19:10 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：依據已簽核之母計畫 [batch_blueprint.md](../batch_blueprint.md) §3 批次中繼停靠豁免授權，本中繼子計畫標記 `[跳過/免測]`，統一留待母計畫 `aw.batch-review` 總驗收。
