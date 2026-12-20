# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_01 `core.foundation.dag` 偏序原語、SDK 57 符號擴容與內核拓樸收斂
> 建立日期：2026-12-20
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade
> 狀態：Completed
> 模型：Unknown

> 模板版本：v1.4

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元與邊界測試 | 驗證 `core.foundation.dag` 與 `core.surface.sdk` 同源匯出、雙向 `after`/`before` 夾層插入、亂序確定性、菱形波次 `waves`、平行邊去重、異質 `key_fn`、空圖 `KeyError`、確定性最小閉環、自依賴、`append_remaining` 降級與非自反閉包、`sealed` 守門、`missing_target` 與非法輸入攔截 | FR-01, EC-01, EC-02, EC-03, EC-04, EC-06, NFR-01, NFR-03 | `dev test core --no-check --no-contract -k test_foundation_dag_primitive` |
| **FT-02** | 契約測試 | 驗證主 SDK 門面 57 符號鎖（含 `CompiledDag`/`DagCycleError`/`DagNodeSpec`/`compile_dag`）、與 `sdk.advanced` 38 符號零交集及全部宣告式 SDK 契約 | FR-02 | `dev test core --no-check --no-contract -k test_surface_sdk` |
| **FT-03** | 整合回歸測試 | 驗證 `ContributesAggregator` 與 `DependencySolver` 收斂至 `compile_dag` 後在菱形相依、自引用、缺失軟相依與環路降級下維持 `core` 優先與決定性序，並跑全套 `metadata_packaging` E2E | FR-03, EC-02, EC-04 | `dev test core --e2e --no-check --no-contract -k test_metadata_packaging` |
| **FT-04** | 整合回歸測試 | 驗證 `SpaceRegistry` 在 `pos_compose`/`neg_compose` 平行邊、重複 `presets` 不誤報環路，缺失目標維持 `SPACE_NOT_FOUND`，`presets`/`compose` 環路（含自環）轉譯為 `SPACE_CYCLE` | FR-03, EC-04, EC-05 | `dev test core --no-check --no-contract -k test_space_registry_dag_parallel_edges_and_errors` |
| **RT-01** | 靜態與活規格守門 | 驗證 Gate 0（DAG 白名單、`_ALLOWED_FROZEN_INIT_FNS`、零 `Any`/零 `assert`/零工單編號、Py3.11 語法）與 18 份 Core Living Specs 1:1 AST 對齊（註：5 份 `aw_*.md` 待 `sub_04` 登記 `_DRAFT_SPECS`） | FR-04, NFR-01, NFR-02 | `dev test core --no-check --no-contract -k test_core_architecture` ＋ Core 18 Living Specs AST 檢核 |
| **RT-02** | 全量回歸測試 | `-O -B -W error::ResourceWarning -W error::SyntaxWarning` 下執行 `dev check dev`、`dev test dev --all-scopes` 與 `dev test core --no-check` 全套日常邏輯與契約測試 | FR-01~FR-04, NFR-02 | `RUN_OPT=1 SKIP_META=1 run_v2_tests.py fast` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `core` targeted `test_foundation_dag_primitive`: `1/1 PASS (2.8s)`，0 ResourceWarning | 2026-12-20 14:55 |
| **FT-02** | `Passed` | `core` targeted `test_surface_sdk`: `15/15 PASS (7.9s)`，57 主符號與 38 進階符號零交集通過 | 2026-12-20 14:55 |
| **FT-03** | `Passed` | `core` targeted `test_dag_convergence_aggregator_and_solver` (`1/1 PASS, 2.9s`) ＋ `test_metadata_packaging --e2e` (`8/8 PASS, 21.7s`) | 2026-12-20 14:58 |
| **FT-04** | `Passed` | `core` targeted `test_space_registry_dag_parallel_edges_and_errors`: `1/1 PASS (2.7s)` | 2026-12-20 14:55 |
| **RT-01** | `Passed` | `test_core_architecture`: `8/8 PASS (17.8s)`；18 份 Core Living Specs 1:1 AST 校驗 `18_CORE_SPECS_OK` | 2026-12-20 14:55 |
| **RT-02** | `Passed` | `-O -B -W error::ResourceWarning`: `dev check dev` (`files=27, fails=0, warns=0`)、`dev test dev --all-scopes` (`55/55 PASS`)、`dev test core --no-check` (`68/68 PASS`)；Pre-UX 冷眼盲審 `REVIEW_STATUS: PASSED` | 2026-12-20 15:02 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認 `core.foundation.dag` 與 `core.surface.sdk` 57 符號擴容及三處內核收斂（`aggregator`/`solver`/`registry`）符合預期（本子計畫屬純微內核原語與內部收斂，無互動式 UI 變更，可選實機檢視或標記 `[跳過/免測]`） | `[跳過/免測]` | 2026-12-20 開發者確認免測 |
