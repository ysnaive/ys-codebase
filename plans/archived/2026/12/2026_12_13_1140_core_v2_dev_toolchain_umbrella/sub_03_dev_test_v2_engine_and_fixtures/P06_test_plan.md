# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Dev 2.0 Test 引擎與 TestFixture 工具集 (`sub_03_dev_test_v2_engine_and_fixtures`)  
> 建立日期：2026-12-13  
> 所屬主計畫：2026_12_13_1140_core_v2_dev_toolchain_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

> 本子計畫屬三步驟拆解之步驟 1（依 `[P00:DR-01]` 明確排除撰寫／遷移實際 `dev`/`core` 測試檔，完整自測與遷移歸 `sub_04` / `sub_05`）；以下以既有 Core `gate0`、`dev` 回歸套件與臨時隔離沙盒端對端冒煙驗證全量契約與合規性。

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 架構與活規格守門 | 驗證 Core `PUBLIC_TEST_SANDBOX_ENV_KEY` / `PUBLIC_ENV_ALLOWLIST` / `is_test_sandbox_active`、全倉 AST 依賴 DAG、`foundation.md` 1:1 契約對齊、`dev.md` Draft 標記與 0 `ResourceWarning`。 | FR-01, NFR-01, NFR-03 | `python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite gate0` |
| **FT-02** | 契約編譯與建置回歸 | 驗證新增 `TestGroup` (`dev test`)、`TestConfig` 與 `CheckConfig` 可覆寫預設後，`core.compile_contracts` 與 `dev build dev` 確定性打包及既有 Stage 1 橋接 100% 通過。 | FR-06, EC-08, NFR-01 | `python -B -W error::ResourceWarning core_v2/tests/test_dev_build_create.py` |
| **FT-03** | 靜態憲法無特例回歸 | 驗證主行程引擎（`tester.py`/`sandbox_provisioner.py`/`models.py`/`module_entry.py`）0 違規、`dev/testing/*.py` 透過 `DevConfig.check.rule_overrides` 預設精準放行且 0 `Any`/0 `# type: ignore`/0 `assert`/0 內部 `core.*` 匯入。 | FR-02, FR-03, FR-05, FR-06, EC-08, NFR-01, NFR-02 | `python -B -W error::ResourceWarning core_v2/tests/test_dev_check.py` |
| **FT-04** | 臨時沙盒端對端冒煙 | 於獨立暫存工作區實機執行 `dev.test --list` 與 `dev.test dev`（自動 `dev build dev` -> 閉包模板配給 -> 隔離 Discovery -> Auto-Contract 2.0 4 測項通過 -> 完整日誌寫入 `cache://dev/test-logs/dev_latest.log` -> 通過沙盒全數清空、0 `ResourceWarning`）。 | FR-01, FR-02, FR-03, FR-04, FR-05, FR-06, EC-04, EC-05, EC-06, NFR-03 | 臨時隔離沙盒呼叫 `dev.test` (`list_only=True` 與預設執行) 並斷言 `exit_code == 0`、`LOG_EXISTS=True`、`LEFT_SANDBOXES=[]` |
| **FT-05** | 三軸與邊界契約檢驗 | 實機驗證裸跑基類拋 `SandboxSecurityError`、純 `Logical` 宣告重型能力判 `FAIL`、離線 `NETWORK` 判 `SKIP`、`@test_timeout(0)` 停用、獨佔/串行自動鎖定、`CleanRoomTestFixture` 預設 `E2E`、`@parametrize` 順序無關展開與 Zip Slip 攔截。 | FR-02, FR-03, EC-01, EC-02, EC-03, EC-07 | 臨時純記憶體執行腳本驗證三軸元資料解析、`TestRequirementGate`、基類守門與 `_validate_zip_rel_path` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `Gate 0 verified (62.47s, 0 ResourceWarning)`；Core 活規格 1:1 對齊與 AST 衛生 100% 通過。 | 2026-12-13 14:22 |
| **FT-02** | `Passed` | `[PASS] test_dev_build_create`（`TestGroup` / `TestConfig` 契約編譯與確定性打包全綠）。 | 2026-12-13 14:22 |
| **FT-03** | `Passed` | `[PASS] test_dev_check`（`dev check dev` 0 fail / 0 warn，零硬編碼豁免）。 | 2026-12-13 14:26 |
| **FT-04** | `Passed` | `dev.test --list` 列出 4 項 Auto-Contract；`dev.test dev` 實機 `PASS (passed=4, failed=0, errors=0, skipped=0)`，`dev_latest.log` 落檔且殘留沙盒清單為空 `[]`。 | 2026-12-13 14:25 |
| **FT-05** | `Passed` | `ALL EDGE CONTRACTS VERIFIED OK`（EC-01 裸跑攔截、EC-02 架構衝突 FAIL、EC-03 離線 SKIP、分層超時與 `@test_timeout(0)`、CleanRoom 預設 E2E+串行、`@parametrize` 繼承與 EC-07 Zip Slip 攔截全數通過）。 | 2026-12-13 14:28 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 檢視 `dev.testing` 公開門面 API、三軸宣告／基類設計與 `dev test` 終端極簡摘要輸出格式，確認符合步驟 1 交付預期以推進至 `sub_04`（`dev` 自測上行）。 | `[測試通過]` | 開發者檢視下游模擬用法並確認維持 Class Fixture 與現有 API 設計，指示結案與提交 |
