# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 Dev 靜態憲法檢查引擎 (`dev check 2.0`)  
> 建立日期：2026-12-13  
> 所屬主計畫：2026_12_13_1140_core_v2_dev_toolchain_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 自檢與腳手架驗證 | `dev check dev` 零豁免 0 FAIL / 0 WARN 且完成契約編譯；`dev create fresh_mod` -> `dev check fresh_mod` 100% PASS；`dev build dev` 產出含 `config.schema.json` 與 `tasks.index.json`；`name`/`--all` 互斥校驗。 | FR-01, FR-02, FR-06, EC-01, EC-08, NFR-01, NFR-03 | `core_v2/tests/test_dev_check.py::test_dev_self_check_and_scaffold_pass` |
| **FT-02** | 通用靜態規則驗證 | 驗證 A 類（`MANIFEST_INVALID`/`LEGACY_HOOK_FILE`/`STALE_CONTRACT_ARTIFACT`）、B 類（`FORBIDDEN_CORE_IMPORT`/`INVALID_YSCB_SDK_IMPORT`/`CROSS_MODULE_SOURCE_IMPORT`/`UNDECLARED_THIRD_PARTY_IMPORT`/`FORBIDDEN_PICKLE_IMPORT` 及 Tier 1 放行）、C/D 類全部 20 條規則、`tests/**` 隔離豁免與語法檢核。 | FR-03, FR-04, FR-05, EC-04, EC-05, NFR-03 | `core_v2/tests/test_dev_check.py::test_universal_rules_manifest_import_quality_isolation` |
| **FT-03** | 組態覆寫、契約與預檢 | 驗證 `--static-only` vs 預設 `CONTRACT_COMPILE_FAILED`（含 `contract=fail` 渲染）；`dev build` 預設預檢失敗不破壞既有 `.build/<mod>/` 及 `--no-check` 略過；`config://dev` `rule_overrides`、`rule_severities`（`WARN`/`--strict`/`OFF`）與非法組態拋 `CONFIG_INVALID`。 | FR-02, FR-06, FR-07, EC-03, EC-06, EC-07 | `core_v2/tests/test_dev_check.py::test_config_overrides_contracts_and_build_precheck` |
| **FT-04** | 邊界對齊與部分失敗回歸 | 驗證段級 glob 防跨目錄外洩、Manifest v2 與 Core 雙向對齊（PEP 508 extras / `>= 2.0` / `*` / 必填 `description` / `optional` 物件 / `.whl` / `release` / `onboarding`）、`import urllib.parse`+`urllib.request`、領域 `.eval()`/`.exec()`、`builtins.__import__/vars/dir`、損毀非 JSON、無效 `ModuleId`/不存在目錄與 `check --all`/`build --all` 部分失敗。 | FR-02, FR-03, FR-04, FR-05, EC-02, EC-04, EC-06, EC-07 | `core_v2/tests/test_dev_check.py::test_glob_manifest_ast_parity_and_partial_all` |
| **RT-01** | Stage 1 回歸驗證 | 驗證 `dev create` / `dev build`（含 `core` 合法 `entry` 通過預設預檢）與 `core.install dev@build alpha_mod@build` 實機 Dogfooding 於 `-B` 與 `-O -B` 雙模式無回歸。 | FR-07, NFR-02 | `core_v2/tests/test_dev_build_create.py::run_suite` |
| **RT-02** | Gate 0 雙模式與潔淨守門 | 驗證新增 `test_dev_check.py` 註冊於 `test_gate0.py`（13 套件）與 `dev.md` 契約合規，且全程 0 `ResourceWarning` / 0 `SyntaxWarning`。 | NFR-01, NFR-02 | `python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite gate0` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `-B` 與 `-O -B` 雙模式皆 `[PASS]`；`dev check dev` 零豁免 0 FAIL / 0 WARN、`config.schema.json` 成功編譯封裝。 | 2026-12-13 13:05 |
| **FT-02** | `Passed` | `-B` 與 `-O -B` 雙模式皆 `[PASS]`；全部 A~D 28 條靜態規則精準命中，0 stderr `SyntaxWarning` 雜訊。 | 2026-12-13 13:05 |
| **FT-03** | `Passed` | `-B` 與 `-O -B` 雙模式皆 `[PASS]`；`contract=fail` 渲染、`rule_overrides`/`rule_severities`/`CONFIG_INVALID` 與 `dev build` 預檢/`--no-check` 全過。 | 2026-12-13 13:13 |
| **FT-04** | `Passed` | `-B` 與 `-O -B` 雙模式皆 `[PASS]`；段級 glob 防外洩、Manifest 預設值與控制字元對齊、非法 `entry` / 非 UTF-8 錯誤隔離、`import urllib`+`urllib.parse` 與 `--all` 部分失敗全過。 | 2026-12-13 13:22 |
| **RT-01** | `Passed` | `-B` 與 `-O -B` 雙模式皆 `[PASS]`（`0 ResourceWarning`）；Stage 1 `vfs_access` / `compile_contracts` / `create` / `build` / `dogfood` 全通。 | 2026-12-13 13:22 |
| **RT-02** | `Passed` | `verify_execution_live.py --suite gate0` PASS（`70.45s`, `0 ResourceWarning`）。 | 2026-12-13 13:22 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認 `dev check 2.0` 通用無特例規則集合、`config://dev` 宣告式覆寫語意、`dev check dev` 自檢與 `dev build` 預檢行為符合預期（或指示 `[跳過/免測]` 進入結案）。 | `[跳過/免測]` | 開發者明確指示免測結案 |
