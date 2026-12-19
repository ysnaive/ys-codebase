# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Dev 2.0 公開 SDK Surface、檔案放置檢查補齊與自身測試自舉上行 (`sub_04_dev_self_tests_onboarding`)  
> 建立日期：2026-12-13  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `core_v2/source/dev/sdk.py` 公開 SDK Surface 與單向純契約流向 | 新建 `core_v2/source/dev/sdk.py`（僅依賴 Python 標準庫與 `core.surface.sdk`，附顯式 `__all__`），原生定義 `dev` 全數公開 DTO（`Create*`/`Build*`/`Check*`/`Test*`/`DevConfig`/`CheckConfig`/`TestConfig`/`CheckSeverity`）與 4 支 `TaskRef`（`DEV_CREATE_REF`、`DEV_CHECK_REF`、`DEV_BUILD_REF`、`DEV_TEST_REF`）；`dev/models.py` 與內部模組統一透過 `from yscb.dev.sdk import ...` 匯入，消除雙載入類別身分分裂，並支援下游模組透過 `from yscb.dev.sdk import ...` 執行強型別 `ctx.call(...)`。 | P0 | [P00:DR-01] |
| **FR-02** | `dev/testing/worker.py` 只讀 `yscb.<mod>.sdk` MetaPath Shim | 於 `worker.py` 啟動後在 `sys.meta_path` 尾部冪等掛載唯讀 `_SandboxSdkMetaFinder`，將 `yscb`、`yscb.<mod_pkg>`、`yscb.<mod_pkg>.sdk`（含子模組）映射至 `sandbox_modules_dir/<mod_dir>/sdk(.py\|/__init__.py)`（支援 `-`/`_` 模組目錄名正規化，必要時退回 `dev_root`），確保 `LogicalTestFixture` 直接匯入受測模組內部碼時零 `ModuleNotFoundError`，且絕不干擾 `ProtectedModuleLoader` 置頂 `_ScopedModuleFinder`。 | P0 | [P00:DR-01] |
| **FR-03** | `dev check 2.0` 補齊 5 條檔案放置與測試基類規則及 `yscb.<self>.sdk` 放行 | 於 `KNOWN_RULE_IDS` 補齊 5 條預設全 `FAIL` 通用規則（零模組名硬編碼，皆受 `config://dev` 宣告覆寫）：`SCATTERED_CONFIG_FILE`（根目錄 `config.*.json(.tmpl)`）、`INVALID_CONFIGURABLE_FILE`（`configurable/` 僅許 `config.*.json`/`config.*.json.tmpl`/`_format.json` 且合法 UTF-8 JSON）、`LEFTOVER_TEMP_FILE`（`*.tmp`/`*.bak`/`*.orig`/`*~`）、`TEST_BASE_CLASS_VIOLATION`（`tests/**/test_*.py` 禁直繼 `unittest.TestCase`）、`DOCS_PATH_POLLUTION`（`docs/**/*.md` 禁硬編碼 `project://source/`）；同步修補 `ast_rules.py` 雙分支放行 `yscb.<self>.sdk`。 | P0 | [P00:DR-02] |
| **FR-04** | `dev` 自身測試全面上行自舉並除役過渡測試檔 | 依 `testing-sop` 鐵律 1 子系統 1:1 歸戶建立 `core_v2/source/dev/tests/{__init__,test_scaffold,test_builder,test_checker,test_sdk,test_testing_kit,test_runner}.py`，完整移植 `core_v2/tests/test_dev_{build_create,check}.py` 並補齊 `dev.testing`、`dev test 2.0`、`yscb.dev.sdk` 與新 `dev check` 規則實測；達成 `dev check dev`、`dev build dev`、`dev test dev`（預設及 `--full`/`--all-scopes`）全綠，並正式刪除 `core_v2/tests/test_dev_{build_create,check}.py`。 | P0 | [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 下游模組未宣告 `dev` 依賴卻匯入 `yscb.dev.sdk`，或 `dev/sdk.py` 嘗試匯入非純契約符號 | 跨模組未宣告依賴由 Core `ProtectedModuleLoader` 與 `dev check` 雙重攔截；`sdk.py` 私有同層匯入由 `ProtectedModuleLoader(is_sdk=True)`／`core.compile_contracts` 攔截，`dev/sdk.py` 零私有匯入與零 `advanced` 依賴另由 `test_sdk.py` 實機守門 |
| **EC-02** | `worker.py` `_SandboxSdkMetaFinder` 遇不存在模組、無 `sdk.py`/`sdk/__init__.py`、或 `WorkspaceTestFixture.client()` 同時啟用 `ProtectedModuleLoader` | 缺檔時回傳 `None` 由 Python 標準拋 `ModuleNotFoundError` 且不殘留半初始化 `sys.modules` 鍵；置尾安裝確保不搶佔 `_ScopedModuleFinder` 置頂權 |
| **EC-03** | `tests/**/test_*.py` 以 `unittest.TestCase`、`import unittest as ut; ut.TestCase` 或 `from unittest import TestCase as TC` 直接繼承 vs 繼承 `LogicalTestFixture` / 自訂中間基類 | 前三者全數觸發 `TEST_BASE_CLASS_VIOLATION` (`FAIL`)；繼承 `dev.testing` 基類或非 `unittest.TestCase` 中間類別放行 |
| **EC-04** | `configurable/` 含非標準檔名、損毀 JSON 語法或空目錄 | 非標準檔名或非合法 UTF-8 JSON 均報 `INVALID_CONFIGURABLE_FILE` (`FAIL`)；空目錄或合規 JSON 放行 |
| **EC-05** | `SCATTERED_CONFIG_FILE` / `LEFTOVER_TEMP_FILE` / `DOCS_PATH_POLLUTION` / `TEST_BASE_CLASS_VIOLATION` 遭遇 `.yscbignore` 或 `config://dev` 覆寫 | 尊重 `.yscbignore` 過濾（`LEFTOVER_TEMP_FILE` 掃描於排除規則後；規則皆走 `_emit_finding` 支援 `rule_overrides` 與 `rule_severities` 覆寫為 `WARN`/`OFF`） |
| **EC-06** | 除役 `core_v2/tests/test_dev_{build_create,check}.py` 後執行既有 Core `gate0` 與 `dev check core` | `verify_execution_live.py --suite gate0` 零引用錯誤且 100% 通過；`dev check core` 與 `dev check dev` 皆 0 FAIL |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 依賴純淨與零洩漏 | `dev` 維持 Tier 0（100% Python 3.11+ 標準庫 + 純 SDK 門面）；`dev check dev` 0 FAIL / 0 WARN；`dev test dev` 全程 `-W error::ResourceWarning` 與 `sys.unraisablehook` 0 洩漏 |
| **NFR-02** | 空間隔離與工作流紀律 | 1.x 主線 (`ys_codebase/source/**`、`docs/**`) 零改動；單次檔案寫入/編輯 $\le 150$ 行；跑測後 `git status` 零暫存殘留 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]` `ProtectedModuleLoader` 純契約守門與 `from yscb.<self>.sdk`**: Core `module_slot.py` 對 `sdk.py` 啟用 `is_sdk=True` 禁止匯入私有實作，且開放 `target_mod_pkg == caller_mod_pkg` 白名單；內部程式碼統一 `from yscb.dev.sdk import ...` 即可與下游共享同一個 `_yscb_v2_sdk_*` 類別物件。
- **`[!NOTE]` `worker.py` `yscb` 虛擬命名空間與 `WorkspaceTestFixture` 共存**：`ProtectedModuleLoader._global_dunder_import` 透過 `_scoped_import` 攔截業務模組的 `yscb.*` 匯入，絕不讀取宿主 `sys.modules["yscb"]`；測試 Worker 掛載於 `sys.meta_path` 尾部的唯讀 `_SandboxSdkMetaFinder` 僅服務測試進程直接匯入（`LogicalTestFixture`），二者正交零干擾。
- **`[!NOTE]` `dev.md` Draft 標記守門**：`core_v2/tests/test_gate0.py` 檢核 `dev.md` 仍帶 `Draft` 字樣（直到 `sub_06` 才升格為正式 Active Living Spec），更新狀態註記時必須保留 `Draft`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[Public SDK SSOT]
  core_v2/source/dev/sdk.py (stdlib + core.surface.sdk only)
    ├── Downstream modules -> ProtectedModuleLoader -> from yscb.dev.sdk import DEV_*_REF, DTOs
    ├── Dev internal code (module_entry.py, dev/models.py) -> from yscb.dev.sdk import ...
    └── LogicalTestFixture direct import -> worker.py _SandboxSdkMetaFinder (tail of sys.meta_path)
          -> maps yscb.<mod>.sdk -> sandbox/.modules/<mod>/sdk(.py|/__init__.py)

[Dev Check 2.0 File Placement & Test Base Rules]
  dev/checker.py (KNOWN_RULE_IDS +5 -> 34 rules, all default FAIL, zero module hardcoding)
    ├── Root scan        -> SCATTERED_CONFIG_FILE (config.*.json / config.*.json.tmpl)
    ├── configurable/    -> INVALID_CONFIGURABLE_FILE (allowed names + valid UTF-8 JSON)
    ├── Source tree      -> LEFTOVER_TEMP_FILE (*.tmp / *.bak / *.orig / *~)
    ├── docs/**/*.md     -> DOCS_PATH_POLLUTION (hardcoded project://source/)
    └── tests/**/test_*.py -> SYNTAX_ERROR + TEST_BASE_CLASS_VIOLATION (forbid direct unittest.TestCase)
  dev/ast_rules.py       -> allow yscb.<self>.sdk (dep_pkg == module_id.replace("-", "_"))
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/dev/sdk.py` | New | `yscb.dev.sdk` 公開純契約門面（所有公開 DTO、組態與 4 支 `TaskRef` 之 SSOT） |
| `core_v2/source/dev/module_entry.py` | Modify | 公開 DTO 與 `DevConfig` 改由 `from yscb.dev.sdk import ...` 直接匯入 |
| `core_v2/source/dev/dev/models.py` | Modify | 改由 `from yscb.dev.sdk import ...` 轉匯出公開 DTO 與組態（附顯式 `__all__` 通過 `UNUSED_OR_DUPLICATE_IMPORT`），僅保留內部 `CompileContracts*` 與 `CORE_COMPILE_CONTRACTS_REF` |
| `core_v2/source/dev/dev/ast_rules.py` | Modify | 放行 `yscb.<self>.sdk` 雙分支；新增 `audit_test_base_classes(tree)` 供 `TEST_BASE_CLASS_VIOLATION` 檢核 |
| `core_v2/source/dev/dev/checker.py` | Modify | `KNOWN_RULE_IDS` 註冊 5 條新規則並於 `check_single_module` 實作檔案放置、`configurable/`、暫存檔、`docs/` 與 `tests/` 基類檢查 |
| `core_v2/source/dev/dev/testing/worker.py` | Modify | 新增 `_SandboxSdkMetaFinder` 並於 `_bootstrap_worker_sys_path` 尾部冪等掛載（支援 `yscb.<mod>.sdk` 直接匯入） |
| `core_v2/source/dev/tests/__init__.py` | New | `dev` 自身測試套件標記檔 |
| `core_v2/source/dev/tests/test_scaffold.py` | New | `dev create` 測試（移植自 `test_dev_build_create.py`） |
| `core_v2/source/dev/tests/test_builder.py` | New | `dev build` 測試（移植自 `test_dev_build_create.py`） |
| `core_v2/source/dev/tests/test_checker.py` | New | `dev check` 測試（移植自 `test_dev_check.py` 並補齊 5 條新規則與 `yscb.<self>.sdk` 測試） |
| `core_v2/source/dev/tests/test_sdk.py` | New | `yscb.dev.sdk` 純契約公開面與跨模組下游實機呼叫 `ctx.call(DEV_*_REF, ...)` 測試 |
| `core_v2/source/dev/tests/test_testing_kit.py` | New | `dev.testing` 三軸裝飾器、門禁、超時、參數化、斷言庫、壓測／效能原語與基類守門測試 |
| `core_v2/source/dev/tests/test_runner.py` | New | `dev test 2.0` 四階段引擎、`sandbox_provisioner`、軌道防火牆與 `CleanRoomTestFixture` E2E 測試 |
| `core_v2/tests/test_dev_build_create.py` | Delete | 移植至 `core_v2/source/dev/tests/` 完成後正式除役 |
| `core_v2/tests/test_dev_check.py` | Delete | 移植至 `core_v2/source/dev/tests/` 完成後正式除役 |
| `core_v2/tests/test_gate0.py` | Modify | 隨除役移除 `tests.test_dev_build_create` 與 `tests.test_dev_check` 匯入及 `all_suite_mods` 條目（`13 -> 11`） |
| `core_v2/sub_module_design/dev/dev.md` | Modify | 更新 Stage 4 狀態註記與 `yscb.dev.sdk` / `dev check` 規則摘要（保留 Draft 標記） |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `sdk.py` 維持 0 私有匯入與 0 `core.surface.sdk.advanced` 依賴（僅依賴 stdlib + `core.surface.sdk`），而內部僅供 `dev` 呼叫 `core.compile_contracts` 之 `CompileContractsRequest`/`CompileContractsReply` 留在 `dev/models.py`，維持公開契約最小化與純淨度。
- **[P02:DR-02]** `worker.py` 的 `_SandboxSdkMetaFinder` 掛載於 `sys.meta_path` 尾部並僅處理 `yscb` 與 `yscb.*` 前綴；對應模組目錄按 `exact id` 或 `mod_pkg.replace("_", "-")` 解析於 `sandbox_modules_dir`（必要時回退 `dev_root`）；因 `dev/testing/worker.py` 本身負責建立此 shim，其 `sys.meta_path` 寫入遵循既有 `config://dev` 宣告式覆寫邊界（`worker.py` 不另行新增核心特判）。
- **[P02:DR-03]** `LEFTOVER_TEMP_FILE` 檢查對象為排除規則過濾後之非目錄檔案（比對 `*.tmp`、`*.bak`、`*.orig` 與 `*~`）；`INVALID_CONFIGURABLE_FILE` 檢查 `configurable/**` 所有非排除檔案（僅允許頂層 `config.*.json`、`config.*.json.tmpl` 或 `_format.json`，且內容須通過 `json.loads` UTF-8 驗證）。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core_v2/source/dev/sdk.py (exposed as yscb.dev.sdk)
DEV_CREATE_REF: Final[TaskRef[CreateModuleInput, CreateModuleOutput]]
DEV_CHECK_REF: Final[TaskRef[CheckModuleInput, CheckModuleOutput]]
DEV_BUILD_REF: Final[TaskRef[BuildModuleInput, BuildModuleOutput]]
DEV_TEST_REF: Final[TaskRef[TestModuleInput, TestModuleOutput]]
__all__: tuple[str, ...]  # all public DTOs, CheckSeverity, CheckConfig, TestConfig, DevConfig, DEV_*_REF

# core_v2/source/dev/dev/ast_rules.py
def audit_test_base_classes(tree: ast.Module) -> list[CheckFinding]: ...

# core_v2/source/dev/dev/checker.py
# KNOWN_RULE_IDS += {
#   "SCATTERED_CONFIG_FILE", "INVALID_CONFIGURABLE_FILE",
#   "LEFTOVER_TEMP_FILE", "TEST_BASE_CLASS_VIOLATION", "DOCS_PATH_POLLUTION",
# }

# core_v2/source/dev/dev/testing/worker.py
class _SandboxSdkMetaFinder(importlib.abc.MetaPathFinder):
    def __init__(self, sandbox_modules_dir: Optional[str], dev_root: str, target_module: str) -> None: ...
    def find_spec(self, fullname: str, path: Optional[Sequence[str]] = None, target: Optional[ModuleType] = None) -> Optional[ModuleSpec]: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：新增 5 條 `dev check` 規則預設均回報 `CheckSeverity.FAIL`；`_SandboxSdkMetaFinder` 找不到目標模組或 `sdk.py`/`sdk/__init__.py` 時回傳 `None` 由匯入系統拋 `ModuleNotFoundError`。
- **階段決策紀錄**：`[P03:DR-01]` `DEV_CREATE_REF`/`DEV_CHECK_REF`/`DEV_BUILD_REF`/`DEV_TEST_REF` 之 `task_id` 精確對應 `dev.create`/`dev.check`/`dev.build`/`dev.test`，與 `DevModule` 編譯後 `tasks.index.json` 1:1 對齊。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-04 皆已於介面簽名與實作任務中完整對齊
- [x] **邊界防護**：EC-01 ~ EC-06 皆有具體攔截與隔離設計
- [x] **依賴純淨**：100% 符合 NFR-01 / NFR-02 約束
- **靈魂拷問與防護解法**：
  - *問*：`dev/testing/worker.py` 新增 `sys.meta_path` 操作會否觸發 `dev check`？*答*：`dev/ast_rules.py` 僅攔截 `sys.path` 寫入（`FORBIDDEN_SYS_PATH_MUTATION`），且 `worker.py` 已在 `_default_check_rule_overrides()` 合法宣告，執行期仍會以 `dev check dev` 實機驗證 0 FAIL / 0 WARN。
  - *問*：`dev test` 跑 `dev` 自身測試時（`target_module == "dev"`），`sandbox_modules_dir/dev/sdk.py` 來自最新 `@build.zip` 還是宿主持久檔？*答*：來自最新 `@build.zip` 解包後之 `sandbox/.modules/dev/sdk.py`，因此 `_SandboxSdkMetaFinder` 優先查 `sandbox_modules_dir` 嚴守 `@build` 隔離原則。
  - *問*：`dev/models.py` 寫 `from yscb.dev.sdk import ...` 後，於宿主直接執行 `core.compile_contracts` 子行程編譯 `dev` 時能否成功？*答*：`core.compile_contracts` 透過 `ProtectedModuleLoader` 載入 `module_entry.py`（已註冊 `sdk_catalog` 並開放 `A == B` 自引用），實作後必以實機 `dev check dev` + `dev build dev` 驗證！

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `docs/dev/README.md` | N/A | 1.x 文檔禁止更動（見範圍排除） |
| **專題手冊** | `core_v2/sub_module_design/dev/dev.md` | Modify | 同步 Stage 4 狀態、`yscb.dev.sdk` 與 `dev check` 34 條規則摘要（維持 Draft） |
| **設計決策** | `docs/dev/DESIGN_NOTES.md` | N/A | 1.x 文檔禁止更動 |
| **微觀註解** | `core_v2/source/dev/sdk.py` 等源碼 Docstrings | Modify | 同步公開 SDK、新規則與 MetaPath Shim 職責邊界 Docstring |
| **發布日誌** | `CHANGELOG.md` | Modify | 於 P07 結案階段記錄 `sub_04` 變更摘要 |

- **決策定稿**：**[P04:DR-01]** 先落地 `sdk.py` + `worker.py` shim + `dev check` 5 條新規則並通過 `dev check dev`/`dev check core`/`dev build dev`，再分批撰寫 6 支子系統測試檔並以 `dev test dev` 自舉全綠，最後除役舊測試檔。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：建立 `core_v2/source/dev/sdk.py`，改寫 `module_entry.py` 與 `dev/models.py`（含顯式 `__all__`）走 `from yscb.dev.sdk import ...`，並於 `dev/testing/worker.py` 補齊只讀 `_SandboxSdkMetaFinder`
- [x] **TASK-02**：於 `dev/ast_rules.py` 與 `dev/checker.py` 放行 `yscb.<self>.sdk` 並補齊 5 條預設 FAIL 檔案放置與測試基類規則，實機驗證 `dev check dev` / `dev check core` / `dev build dev`
- [x] **TASK-03**：依子系統 1:1 歸戶建立 `core_v2/source/dev/tests/{__init__,test_scaffold,test_builder,test_checker,test_sdk,test_testing_kit,test_runner}.py`，完整移植 `test_dev_{build_create,check}.py` 並補齊 `dev.testing` / `dev test 2.0` / `yscb.dev.sdk` / 新規則全覆蓋測試
- [x] **TASK-04**：實機驗證 `dev test dev`（預設、`--full`、`--all-scopes`）、`dev check dev`、`dev check core`、`dev build dev` 與 `gate0` 全綠，同步更新 `core_v2/tests/test_gate0.py` 並正式刪除 `core_v2/tests/test_dev_{build_create,check}.py`
- [x] **TASK-DOC**：同步更新 `core_v2/sub_module_design/dev/dev.md` Stage 4 註記與相關源碼 Docstrings

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | 實測發現 `worker.py` 急切 `import core.surface.bootstrap` 導致 `--discover` 與無 `YscbClient.local` 之 Worker 每次多耗 ~1.4s，經開發者核准移至 `WorkspaceTestFixture.client()` 按需延遲載入。 | 已改寫並通過全量 `dev test dev` 驗證（`Stage 2 discovery` `4.8s -> 1.7s`）。 |
| TASK-04 | Major (已授權) | 實測定位 `dev test` 佔比 57%~81% 耗時來自 Core VFS 重複 `safe_realpath` / `lstat` / 全路徑行走放大（`201,295` `_getfinalpathname` / 262 檔）；經開發者拍板採方案 B 授權擴充修改 `core_v2/source/core/core/{foundation/primitives,filesystem/fs/atomic,filesystem/vfs/provider}.py` 並去重 `sandbox_provisioner.py` 目錄建立／前置過濾，維持 100% 純 `ScopedVfs`。 | `dev test dev` DAILY `328.8s -> 118.6s`、`--all-scopes` `356.7s -> 110.1s`、`gate0` 雙模 `107.8s -> 47.1~48.7s` 全綠；`foundation_fs` 內 `LogRotator` 跨進程並發測試於 Windows 屬既有競態（未引用本次修改符號），依範疇紀律另報處置。 |
