# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-31  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（擴充） | 驗證 `run_parallel_with_inherited_tls()` 以 `scope_relative(profile_group)` 外包 `ThreadPoolExecutor` 與 `merge_subtree`，確保外層 `OuterDoctor.self_ms` 正確扣除平行牆鐘時間（無重複計帳） | REV-01 | `yscb/source/core/tests/test_surface_bootstrap.py::TestSurfaceBootstrap.test_doctor_parallel_probes_deterministic_order_and_tls_propagation` |
| **ET-01** | 安全／邊界測試（新增） | 驗證本機 provider 缺失預編譯 `<ver>.zip` 而 `index.json` 已宣告 `sha256` 時，源碼打包退路嚴格 Fail-Closed 拋 `PACKAGE_INTEGRITY_ERROR` 並附 `dev build <mod> --release` 可執行修復提示 | REV-02 | `yscb/source/core/tests/test_packaging_installer.py`（`shafail` 負向案例） |
| **FT-02** | 隔離全新 Clone 端到端實測 | 於 `/tmp` 隔離模擬全新 Clone 執行 `python scripts/bootstrap_cabin.py`：驗證 Case A（`main` 正式版釘選）、Case B（`HEAD` `@build` 釘選）、Case C（CI 空 `installed_modules` + `--force-reseed`）均 `rc=0`、零錯誤、零 `MISSING tasks.index.json` | REV-02 | `git archive` 隔離 `/tmp` 實跑 `scripts/bootstrap_cabin.py` 三場景矩陣 |
| **FT-03** | 契約單元測試（新增） | 驗證 `dev` 全部 14 支模組生命週期 CLI 任務均宣告 `DispatchMode.COLD_ONLY`，僅 `dev.health_check` 維持 `DispatchMode.HYBRID` | REV-03 | `yscb/source/dev/tests/test_sdk.py::TestDevSdkPureContract.test_sdk_identity_and_task_refs_alignment` |
| **RT-01** | 全倉靜態、文檔與雙模組回歸 | 驗證 `dev check --all --strict`、`dev test core -j 2`、`dev test dev -j 2`、`kdb docs check --strict`、`doctor --cold --profile` 與 `aw compile && aw release --dry-run` 全綠 | REV-01, REV-02, REV-03 | `python yscb.py dev check --all --strict && dev test core -j 2 && dev test dev -j 2 && kdb docs check --strict` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

- **Pre-UX 靜態覆核 (`REVIEW_STATUS: PASSED`)**：異動 13 檔零工單編號殘留、零 `type: ignore`、零放寬既有斷言、`dev check --all --strict` 10/10 PASS（含 `workspace-launcher` 對 `scripts/bootstrap_cabin.py` 與 `yscb.py` 稽核）。

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `[PASS] core (passed=144, failed=0, errors=0, skipped=0, 22618.4ms)`（含 `OuterDoctor.self_ms < DoctorProbes.total_ms` 斷言） | 2026-12-31 06:54 |
| **ET-01** | Passed | `core` 144/144 PASS（`shafail` 缺預編譯 `.zip` 嚴格拋 `PACKAGE_INTEGRITY_ERROR` 且 `remediation` 含 `dev build shafail --release`） | 2026-12-31 06:54 |
| **FT-02** | Passed | 隔離暫存倉 3 場景實測全綠：Case A `main` 正式版（`rc=0`, 9 模組, 0 漂移, `MISSING tasks.index.json: []`, 空 stderr）；Case B `HEAD` `@build`（`rc=0`, 9 模組, `MISSING tasks.index.json: []`, 空 stderr）；Case C CI 空清冊 `--force-reseed`（`rc=0`, 2 模組, 空 stderr） | 2026-12-31 06:55 |
| **FT-03** | Passed | `[PASS] dev (passed=89, failed=0, errors=0, skipped=0, 53765.3ms)`（14 支 `dev` 任務全為 `COLD_ONLY`、`dev.health_check` 維持 `HYBRID`） | 2026-12-31 06:56 |
| **RT-01** | Passed | `dev check --all --strict` 10/10 PASS；`core@build` + `dev@build` 熱部署完成；`kdb docs check --strict`、`doctor --cold --profile` 與 `aw compile && aw release --dry-run` 全綠 | 2026-12-31 06:57 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：依開發者本輪顯式核准與 [batch_blueprint.md](../batch_blueprint.md) §3 批次中繼授權，完成全量驗證與雙層文檔對齊後封存併入母計畫 `aw.batch-review` 總驗收 `[跳過/免測]`
