# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元＋整合測試（新增） | 驗證 `HealthCheck*` Domain 1 純型別與主 SDK 匯出（63 符號且與 `sdk.advanced` 互斥）、`health_checks` 第 5 擴充點校驗同模組歸屬與 `timeout_sec` 界線、以及 `_render_doctor_report` 渲染。 | FR-01, FR-02, EC-01 | `yscb/source/core/tests/test_surface_cli_e2e_core_b.py::TestSurfaceCliE2ECoreB.test_health_checks_extension_and_doctor_two_phase` |
| **FT-02** | 單元測試（新增） | 驗證 `INVALID_ONBOARDING_COMMAND`（`KNOWN_RULE_IDS` 47 條）能精準攔截無效 `onboarding` 指令並放行別名、佔位符、旗標與跨模組前置提示。 | FR-03 | `yscb/source/dev/tests/test_checker.py::TestDevChecker.test_invalid_onboarding_command_rule` |
| **RT-01** | 子系統全量回歸（`core`） | 驗證 `test_core_architecture`（含 `core.foundation.health` DAG 白名單）、`test_facade_and_zero_leak`（63 主 SDK 符號）、`_cli_e2e_suite`（5 內建擴充點）及全 19 套測試零回歸。 | FR-01, FR-02, NFR-01 | `python yscb.py dev test core --all-scopes -j 2 --cold` |
| **RT-02** | 子系統全量回歸（`dev`）與全倉靜態守門 | 驗證 `dev` 全 11 套測試、`dev.health_check` 探針、`dev check --all --strict` 全倉 10 模組與 `kdb docs check` 零錯誤。 | FR-03, FR-04, NFR-01 | `python yscb.py dev test dev --all-scopes -j 2 --cold`、`python yscb.py dev check --all --strict --cold`、`python yscb.py doctor --cold` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `test_health_checks_extension_and_doctor_two_phase` 通過（含非法嚴重度、跨模組越權探針與超界逾時攔截）。 | 2026-12-27 15:26 |
| **FT-02** | Passed | `test_invalid_onboarding_command_rule` 與 `test_py311_fstring_backslash_rule`（47 規則）通過。 | 2026-12-27 15:35 |
| **RT-01** | Passed | `core` 172/172 通過（`test_core_architecture` 10/10、`test_facade_and_zero_leak` PASS、`test_rc08_cross_proc_locks_and_guards` 複驗 PASS，0 `ResourceWarning`）。 | 2026-12-27 15:31 |
| **RT-02** | Passed | `dev` 82/82 通過（0 `ResourceWarning`）；`dev check --all --strict` 與實機 `python yscb.py doctor --cold` 驗證通過。 | 2026-12-27 15:35 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：實機驗證 `python yscb.py doctor`、`dev check --all --strict` 與 `dev manifest set --onboarding` [跳過/免測]（依母計畫 `batch_blueprint.md` §3 已簽核之中繼子計畫停靠豁免授權，統一收斂至 `aw.batch-review` 總驗收）
