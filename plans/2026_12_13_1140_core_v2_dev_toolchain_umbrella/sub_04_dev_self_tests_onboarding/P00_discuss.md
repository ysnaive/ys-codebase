# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Dev 2.0 公開 SDK Surface、檔案放置檢查補齊與自身測試自舉上行 (`sub_04_dev_self_tests_onboarding`)  
> 建立日期：2026-12-13  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：確認檔案放置對齊 v1 規範，將 `dev check 2.0` 尚未強制檢查的檔案放置／結構與測試基類規則順手補進（預設統一 `FAIL`）；補齊 `dev` 跨模組公開 SDK Surface（`sdk.py` / `yscb.dev.sdk`）；並推進 `sub_04` 將 `dev` 自身測試全面上行至 `core_v2/source/dev/tests/`，移植並除役過渡性 `core_v2/tests/test_dev_build_create.py` 與 `core_v2/tests/test_dev_check.py`，達成 `yscb dev test dev` 自舉全綠。
- **核心目標**：
  1. **Dev 公開 SDK Surface (`core_v2/source/dev/sdk.py`)**：抽離對外 DTO 與 4 支 `TaskRef`（`DEV_CREATE_REF`、`DEV_CHECK_REF`、`DEV_BUILD_REF`、`DEV_TEST_REF`）為純契約單一真理來源（僅依賴 Python 標準庫與 `core.surface.sdk`），供跨模組透過 `from yscb.dev.sdk import ...` 執行強型別 `ctx.call(...)`。
  2. **`dev check 2.0` 檔案放置／結構／測試基類規則補齊（預設統一 `FAIL`）**：於既有零特例規則引擎與 `KNOWN_RULE_IDS` 補齊 5 條 v1 對應規則，並修補 `ast_rules.py` 允許模組匯入自身 `yscb.<self>.sdk`。
  3. **`dev` 自身測試全面上行自舉 (`core_v2/source/dev/tests/`)**：將既有過渡測試無損改寫至 `dev.testing`（`LogicalTestFixture` / `WorkspaceTestFixture` / `CleanRoomTestFixture`），並補齊 `dev test 2.0`、`dev.testing`、新增 `dev check` 規則與 `yscb.dev.sdk` 跨模組實機測試，正式刪除 `core_v2/tests/test_dev_build_create.py` 與 `core_v2/tests/test_dev_check.py`。
- **既有組件復用與查重 (Reuse Discovery)**：
  - `core_v2/source/dev/sdk.py` 直接承接並收斂 `dev/models.py` 既有公開 DTO（`dev/models.py` 轉匯出並保留內部 `CompileContracts*`），零重複定義。
  - 新增 5 條靜態規則直接接入 `dev/checker.py` 既有 `KNOWN_RULE_IDS`、`CheckConfig`（`rule_overrides` / `rule_severities`）與 `_emit_finding`，零新設定機制。
  - 測試全面復用 `sub_03` 落地之 `dev.testing` 基類、三軸裝飾器與強型別斷言。
- **邊界排除 (Explicitly Excluded)**：
  - 不遷移 `core_v2/tests/` 中 Core 2.0 之 9 大核心測試套件，亦不除役 `core_v2/verify_execution_live.py`（留待 `sub_05`）。
  - 不實作 `dev bump-*` / `release-check` / `release` / `release-git` / `index-patch` 與 Active Living Spec 升格（留待 `sub_06`）。
  - 不更動 1.x 主線 (`ys_codebase/source/**`、`docs/**`) 與非目標模組。
- **架構影響範圍**：
  - `core_v2/source/dev/sdk.py`（新建）與 `core_v2/source/dev/{module_entry.py,dev/models.py,dev/checker.py,dev/ast_rules.py,dev/testing/worker.py}`
  - `core_v2/source/dev/tests/`（新建，依子系統 1:1 歸戶：`test_scaffold.py`、`test_builder.py`、`test_checker.py`、`test_testing_kit.py`、`test_runner.py`、`test_sdk.py`）
  - `core_v2/tests/{test_dev_build_create,test_dev_check}.py`（移植完成後刪除）
  - `core_v2/sub_module_design/dev/dev.md`（同步 Stage 4 狀態註記，維持 Draft 標記供 Gate 0 通過）

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `sdk.py` 單向純契約 SSOT、`from yscb.dev.sdk import ...` 統一流向與 `worker.py` SDK Shim**：`core_v2/source/dev/sdk.py` 僅依賴 Python 標準庫與 `core.surface.sdk`，原生定義所有公開 DTO、組態與 4 支 `TaskRef`；`dev` 內部實作（`module_entry.py`、`dev/models.py`）統一透過 `from yscb.dev.sdk import ...` 匯入自身 SDK，確保執行期與下游共享同一份 `_yscb_v2_sdk_*` 類別身分（避免 `from sdk import ...` 雙載入分裂）；`dev/models.py` 僅額外保留內部專用 `CompileContracts*`；`dev.testing` 維持測試 Worker 工具邊界，不混入 `yscb.dev.sdk`。同步於 `dev/testing/worker.py` 尾部掛載輕量唯讀 `sys.meta_path` shim，將 `yscb.<mod>.sdk` 映射至 `sandbox_modules_dir/<mod>/sdk(.py|/__init__.py)`（不干擾 `ProtectedModuleLoader` 置頂 `_ScopedModuleFinder`），確保 `LogicalTestFixture` 直接匯入受測內部模組時零 `ModuleNotFoundError`。
- **[P00:DR-02] 新增 5 條檔案放置與測試基類規則預設統一 `FAIL` 及 `yscb.<self>.sdk` 放行**：維持 `sub_02` 統一無特例與全 `FAIL` 哲學，於 `KNOWN_RULE_IDS` 補齊：
  1. `SCATTERED_CONFIG_FILE`（攔截根目錄 `config.*.json` / `config.*.json.tmpl`）
  2. `INVALID_CONFIGURABLE_FILE`（檢核 `configurable/` 僅含 `config.*.json`、`config.*.json.tmpl` 或 `_format.json`，且內容為合法 UTF-8 JSON）
  3. `LEFTOVER_TEMP_FILE`（檢核 `*.tmp` / `*.bak` / `*.orig` 等殘留暫存檔）
  4. `TEST_BASE_CLASS_VIOLATION`（AST 掃描 `tests/**/test_*.py`，攔截直接繼承 `unittest.TestCase` 之測試類別）
  5. `DOCS_PATH_POLLUTION`（掃描模組 `docs/**/*.md` 是否硬編碼 `project://source/`）
  所有規則皆可由 `config://dev` 宣告式調整嚴重度或檔案豁免；同步修補 `ast_rules.py`（`from yscb.<self> import sdk` 與 `from yscb.<self>.sdk import ...` 雙分支）放行模組自身 `dep_pkg == ctx.module_id.replace("-", "_")`。
- **[P00:DR-03] `dev` 測試子系統 1:1 歸戶與兩階段上行驗證**：遵循 `testing-sop` 鐵律 1，依子系統歸戶至 `core_v2/source/dev/tests/test_<subsystem>.py`，以 `yscb dev test dev`（日常軌道 + `--full` / `--all-scopes`）完成實機自舉全綠後，正式除役 `core_v2/tests/test_dev_build_create.py` 與 `core_v2/tests/test_dev_check.py`。

---

## 3. 開放議題與確認紀錄

- 開發者已確認將 `sdk.py` 公開 Surface 與 `dev check` 檔案放置／測試基類規則補齊併入 `sub_04`，且新增規則預設統一為 `FAIL`（全數無未決議題）。
