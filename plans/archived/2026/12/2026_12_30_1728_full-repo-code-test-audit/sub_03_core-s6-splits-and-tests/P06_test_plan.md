# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-30  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 架構與門面契約測試 | 驗證 13 檔拆檔後全部父套件 `__all__` / `_LAZY_EXPORTS`（`sdk`=63、`advanced`=46）、6 域 DAG、PEP 562、AST 靜態守則與 `module_loader`/`notices` 白名單 | FR-01, FR-02, NFR-01 | `yscb/source/core/tests/test_core_architecture.py`、`yscb/source/core/tests/test_surface_sdk.py` |
| **FT-02** | 單元與 `T-06` 新增覆蓋 | 新增 `test_core_doctor_real_e2e`、`test_detect_module_drift_fast_and_emit_notice`、`test_fast_hot_cli_session_and_wrapper`、`test_health_check_dto_negative_validation` 與 `test_launcher_audit` 協定/旗標同步斷言 | FR-03, FR-04 | `yscb/source/core/tests/{test_foundation,test_surface_cli,test_surface_cli_e2e_core_b,test_launcher_audit}.py` |
| **ET-01** | 全量 E2E 與零孤兒檢核 | 驗證移除 `_reap_before_assert_orphans` 後 Daemon/RC/CLI 全體 E2E 零孤兒進程洩漏、PTY 逾時安全與 `yscb.py` `--json` 旗標不誤吞 | FR-03, EC-01 | `python yscb.py dev test core --all-scopes -j 2` |
| **RT-01** | 全倉靜態與文檔檢核 | 全倉 10 目標嚴格靜態檢查、48 篇受管文檔一致性與 `doctor` 狗食 | NFR-01 | `python yscb.py dev check --all --strict`、`python yscb.py kdb docs check`、`python yscb.py doctor` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 / FT-02 / ET-01** | Passed | `python yscb.py dev test core --all-scopes -j 2` -> `[PASS] core (passed=201, failed=0, errors=0, skipped=0, 179302.4ms)`（27 檔全過，零孤兒洩漏） | 2026-12-30 19:58 |
| **RT-01** | Passed | `dev check --all --strict` 10/10 `[PASS]`（`core` 182 檔）；`kdb docs check` 48 份 `errors=0, warns=0`；`doctor` `[OK]` | 2026-12-30 19:58 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：依據已簽核之母計畫 [batch_blueprint.md](../batch_blueprint.md) §3 批次中繼停靠豁免授權，本中繼子計畫標記 `[跳過/免測]`，統一留待母計畫 `aw.batch-review` 總驗收。
