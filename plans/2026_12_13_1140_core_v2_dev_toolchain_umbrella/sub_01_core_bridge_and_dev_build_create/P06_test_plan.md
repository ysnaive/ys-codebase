# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 統一能力橋接與 Dev 2.0 骨架 / `dev create` / `dev build` (`sub_01_core_bridge_and_dev_build_create`)  
> 建立日期：2026-12-13  
> 所屬主計畫：2026_12_13_1140_core_v2_dev_toolchain_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合測試 | 驗證 `resolve_vfs_access_policy`：預設授予 `dev`、`vfs_access` 顯式覆寫撤銷 `dev` 並改授 `custom_tool`（實測 `ScopedVfs` 讀寫與拒絕）、非法核心/隔離協議與未知鍵拋 `CONFIG_INVALID` | FR-01, EC-01, EC-02 | `core_v2/tests/test_dev_build_create.py::test_vfs_access_policy_config_driven` |
| **FT-02** | 整合測試 | 驗證 `factory.py` fallback probe 產出完整 `_schema.json`（`ContributesSchemaBundle.from_json()` 往返通過）與 `core.compile_contracts`（`core` 內建編譯、含 `config_type` + `extension_points` 模組編譯） | FR-02, FR-03 | `core_v2/tests/test_dev_build_create.py::test_compile_contracts_core_schemas_and_tier1` |
| **FT-03** | 邊界測試 | 驗證 Tier 1 兩段式編譯：延遲匯入第三方庫模組免 `.venv` 秒速以 `core_subprocess` 編譯且不建立 `.venv`；頂層急切匯入缺相依模組失敗回傳 `ENV_BUILD_FAILED` 與明確 `remediation` | FR-03, EC-03 | `core_v2/tests/test_dev_build_create.py::test_compile_contracts_core_schemas_and_tier1` |
| **FT-04** | 端到端測試 | 驗證 `dev create` 正向骨架生成與重複模組／保留字 `core`／非法 ID 攔截，以及 `dev build`（`dev`/`alpha_mod`/`core`/`--no-clean`/`--all` 部分失敗 `exit_code == 1` 且保留舊產物、零源碼樹污染、保留 `tests/`、排除 `.yscbignore`、確定性 `create_system == 3` 與位元一致 SHA-256） | FR-04, FR-05, EC-04, EC-05, EC-06, EC-07, NFR-02 | `core_v2/tests/test_dev_build_create.py::test_dev_create_build_and_install_dogfood` |
| **FT-05** | 自舉安裝 E2E | 於全新潔淨工作區實機執行 `core.install dev@build alpha_mod@build`，驗證 `.modules/dev/tasks.index.json` 存在、`configurable/` 已剝離，並直接調用已安裝之 `alpha_mod.status` 與 `dev.create beta_mod` | FR-04, FR-05, FR-06 | `core_v2/tests/test_dev_build_create.py::test_dev_create_build_and_install_dogfood` |
| **RT-01** | 憲法與活規格回歸 | 執行 `gate0` 雙模（`-B` / `-O -B`）核驗全 Core 18 份 Active Living Specs 1:1 對齊、六域單向 DAG、0 `Any` / `SyntaxWarning` / `ResourceWarning` 與 `test_dev_build_create.py` AST 納管；同步驗證 `core_v2/source/dev/` 純 SDK 匯入邊界 | FR-06, NFR-01, NFR-03 | `python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite gate0`（及 `-O -B`） |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 ~ FT-05 (-B)** | `Passed` | `$env:PYTHONPATH='core_v2;core_v2/source/core'; python -B -W error::ResourceWarning core_v2/tests/test_dev_build_create.py` $\to$ `[PASS]`，`0 ResourceWarning`（含白名單拼錯協議與 `core` 覆寫拒絕案例） | 2026-12-13 12:21 |
| **FT-01 ~ FT-05 (-O -B)** | `Passed` | `$env:PYTHONPATH='core_v2;core_v2/source/core'; python -O -B -W error::ResourceWarning core_v2/tests/test_dev_build_create.py` $\to$ `[PASS]`，`0 ResourceWarning` | 2026-12-13 12:21 |
| **RT-01 (`gate0` -B)** | `Passed` | `SELECTED VERIFICATIONS PASSED (gate0, 49.33s, 0 ResourceWarning)!`（含 18 份活規格 1:1 與 12 份測試檔 AST 自檢） | 2026-12-13 12:20 |
| **RT-01 (`gate0` -O -B)** | `Passed` | `SELECTED VERIFICATIONS PASSED (gate0, 47.86s, 0 ResourceWarning)!`；`core_v2/source/dev/` 0 `SyntaxWarning`、純 `core.surface.sdk` / `sdk.advanced` 匯入 | 2026-12-13 12:21 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認 Stage 1 成果（Core 統一 `vfs_access` + `core.compile_contracts` + `core_v2/source/dev/` 之 `dev create` / `dev build` 與專屬測試通過），裁定進入 Phase 07 結案或調整細節 | `[跳過/免測]` | 開發者顯式確認免測結案並 commit |
