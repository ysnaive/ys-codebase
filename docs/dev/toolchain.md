---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/dev/contributes/core.json"
  - "yscb/source/dev/contributes/agents-workflow.json"
  - "yscb/source/dev/dev/ast_rules.py"
  - "yscb/source/dev/dev/builder.py"
  - "yscb/source/dev/dev/checker.py"
  - "yscb/source/dev/dev/discovery.py"
  - "yscb/source/dev/dev/releaser.py"
  - "yscb/source/dev/dev/sandbox_provisioner.py"
  - "yscb/source/dev/dev/tester.py"
  - "yscb/source/dev/dev/testing/__init__.py"
  - "yscb/source/dev/dev/testing/assertions.py"
  - "yscb/source/dev/dev/testing/contract.py"
  - "yscb/source/dev/dev/testing/filter_expr.py"
  - "yscb/source/dev/dev/testing/fixtures.py"
  - "yscb/source/dev/dev/testing/requirements.py"
  - "yscb/source/dev/dev/testing/sandbox.py"
  - "yscb/source/dev/dev/testing/worker.py"
related_docs:
  - "./README.md"
  - "./DESIGN_NOTES.md"
  - "../core/README.md"
last_updated: "2026-12-26"
---

# `dev 2.0` 工具鏈內部設計手冊

本手冊詳述 `dev 2.0` 五大核心子系統的內部資料流、演算法與契約邊界：靜態憲法檢查、確定性三契約建置、二層隔離沙盒測試與 Auto-Contract 2.0、宣告式變更集與 DAG 純淨發布管線，以及 `contributes/core.json` 保護與放行規則。

---

## 1. 統一無特例 AST 靜態憲法檢查 (`dev/checker.py` & `dev/ast_rules.py`)

`dev check` 遵循「引擎零模組名硬編碼特判」原則，共定義 **46 條** `KNOWN_RULE_IDS`（涵蓋 **6 大類別**），所有規則預設嚴重度皆為 `FAIL`，並統一透過 `config://dev`（`CheckConfig`）宣告式覆寫檔案豁免（區段級 POSIX glob，`*` 不跨 `/`、`**` 跨任意層）或嚴重度（`FAIL` / `WARN` / `OFF`）。

### 1.1 46 條靜態與契約規則矩陣

| 類別 (`category`) | 數量 | 規則識別碼 (`KNOWN_RULE_IDS`) | 檢查範圍與核心不變量 |
| :--- | :---: | :--- | :--- |
| `MANIFEST` | 1 | `MANIFEST_INVALID` | 驗證 `manifest.json` 12 鍵閉集、`schema_version == 2`、`ModuleId`、四段 `SemVer4`、`dependencies` / `optional`（`{"version", "hint"}`）、`pip_dependencies`（PEP 503/440）、`venv_group` 與 `entry` 存在性 |
| `STRUCTURE` | 10 | `LEGACY_HOOK_FILE`, `STALE_CONTRACT_ARTIFACT`, `SCATTERED_CONFIG_FILE`, `INVALID_CONFIGURABLE_FILE`, `LEFTOVER_TEMP_FILE`, `TEST_BASE_CLASS_VIOLATION`, `MODULE_README_MISSING`, `DOCS_PATH_POLLUTION`, `DOCS_INTERNAL_TAG_POLLUTION`, `LOCALE_JSON_INVALID` | 攔截 1.x `scripts/hook.*.py`、源碼殘留契約檔、根目錄散落 `config.*`、非法 `configurable/` 檔名或損毀 JSON、`.tmp`/`.bak`/`.orig`/`~` 暫存檔、直接繼承 `unittest.TestCase`（須改承 `dev.testing` 基類）、缺漏或空白根 `README.md`、模組 `.md` 硬編碼源碼路徑（含 `ys_codebase/source/` 與 `_meta/sub_module_design/`）、下游模組文檔（`README.md` / `assets/usage_guide.md` / `assets/config_guide.md`）外洩內部標籤（`FR`/`EC`/`NFR`/`DR`/`REV`/`DN` 編號與 `[DN-...]`，內部 `docs/` 不受此限）與損毀 `locales/*.json` |
| `IMPORT` | 6 | `FORBIDDEN_CORE_IMPORT`, `INVALID_YSCB_SDK_IMPORT`, `CROSS_MODULE_SOURCE_IMPORT`, `UNDECLARED_THIRD_PARTY_IMPORT`, `FORBIDDEN_PICKLE_IMPORT`, `SDK_PURITY_VIOLATION` | 強制僅匯入 `core.surface.sdk(.advanced)`、跨模組僅經已宣告之 `yscb.<dep>.sdk`、禁直導兄弟源碼包、禁未宣告第三方套件（Tier 0 零第三方）、禁 `pickle`/`_pickle`；`sdk.py` / `sdk/*.py` 嚴禁相對匯入與內部依賴 |
| `QUALITY` | 13 | `SYNTAX_ERROR`, `PY311_FSTRING_BACKSLASH`, `SYMTABLE_UNDEFINED`, `SYMTABLE_UNUSED_LOCAL`, `UNUSED_OR_DUPLICATE_IMPORT`, `DUPLICATE_DEF`, `MUTABLE_DEFAULT_ARG`, `FORBIDDEN_ANY`, `FORBIDDEN_TYPE_IGNORE`, `FORBIDDEN_ASSERT`, `FORBIDDEN_PRINT`, `FORBIDDEN_PROCESS_CACHE`, `FORBIDDEN_DYNAMIC_REFLECTION` | `ast.parse` + 純記憶體 `compile` 攔截 `SyntaxError` 與 `SyntaxWarning`；純 AST UTF-8 位元組切片攔截 `ast.FormattedValue.value` 反斜線（確保 Python 3.11 相容，涵蓋源碼、`tests/` 與啟動器）；`symtable` 查未定義／未使用區域變數；AST 與 `tokenize` 攔截冗餘匯入、重複定義、可變預設引數、`Any`、`# type: ignore`、`assert`、`print`、`@lru_cache`/`@cache` 與 `eval`/`exec`/`getattr` 等動態反射 |
| `ISOLATION` | 12 | `FORBIDDEN_IMPLICIT_CWD`, `FORBIDDEN_SYS_PATH_MUTATION`, `FORBIDDEN_OS_ENVIRON`, `FORBIDDEN_RAW_OPEN`, `FORBIDDEN_OS_PATH`, `FORBIDDEN_HOST_PATHLIB`, `FORBIDDEN_SUBPROCESS`, `FORBIDDEN_THREADING_LOCK`, `FORBIDDEN_UNMANAGED_THREAD`, `FORBIDDEN_DAEMON_KILLER`, `FORBIDDEN_GLOBAL_STMT`, `LAUNCHER_STATIC_VIOLATION` | 守護長駐 Daemon、VFS 與工作區啟動器邊界：禁 `getcwd`/`chdir`/`abspath`/`Path.cwd()`、禁異動 `sys.path`、禁直讀 `os.environ`、禁裸 `open()` / `os.path` / `pathlib.Path`、禁裸 `subprocess`、禁 `threading.Lock/Thread` 與 `concurrent.futures`/`multiprocessing`、禁 `sys.exit`/`os._exit`/`input`/`signal.signal`/`importlib.reload`/裸 `except:` 與 `global`；並於 `--all` 檢核 `yscb.host://yscb.py` 純標準庫匯入、不可變全域／類別屬性、頂層匯入與未使用私有符號 |
| `CONTRACT` | 4 | `CONTRIBUTES_JSON_INVALID`, `CONTRIBUTES_SCHEMA_VIOLATION`, `CONTRACT_COMPILE_FAILED`, `EXTERNAL_VALIDATOR_ERROR` | 驗證 `contributes/<target>.json` 語法與目標模組 `contributes/_schema.json`（含 `$ref`/`anyOf`/`enum`/`additionalProperties`），呼叫 `core.compile_contracts` 驗證三契約可編譯性，並執行已註冊之外部 `check_validators` |

### 1.2 檢查流程、外部驗證器與行程內快取

1. **前置組態驗證**：`validate_check_config()` 嚴格檢核 `rule_overrides` 與 `rule_severities`，若含保留非模組 ID、未知規則名、路徑穿越（`..` / `\`）或非法嚴重度，即拋 `CONFIG_INVALID`。
2. **修剪走訪與 `blake2b` 結果快取**：掃描自動排除 `_BUILTIN_SCAN_EXCLUDES` 與 `.yscbignore`（但保留 `tests/` 供語法與基類檢查）。`DevModule` 持有上限 `_PY_AUDIT_CACHE_MAX_ENTRIES = 512` 筆之 `_py_audit_cache`，以檔案內容 16 位元組 `blake2b` 雜湊與邊界上下文作為鍵，避免常駐 Daemon 連跑時重複剖析未改動之 `.py`。
3. **非 `--static-only` 契約與擴充點驗證**：
   - `contributes/<target>.json` 優先讀取已安裝之 `module://<target>/contributes/_schema.json`；未安裝時若 `<target>` 位於 `module.source://`，會即時呼叫 `core.compile_contracts` 取得 Schema。
   - 透過 `ctx.load_contributes()` 解碼 `check_validators` 擴充點（`CheckValidatorContribution`），依 `trigger_contributes_targets` 篩選並以 `CheckValidatorInput` 呼叫外部驗證任務，將回傳 `CheckFinding` 一併套用專案 `rule_overrides` / `rule_severities` 策略。
4. **`--strict` 裁決**：預設僅 `fail_count == 0` 即通過；開啟 `--strict` 時要求 `fail_count == 0` 且 `warn_count == 0`。
5. **工作區級靜態啟動器守門 (`check_workspace_launcher`)**：執行 `dev check --all` 時，若工作區存在 `yscb.host://yscb.py` 或 `project://scripts/bootstrap_cabin.py`，引擎會以純 `ScopedVfs` 追加一份 `workspace-launcher` 報告（零模組名硬編碼）：
   - 對 `yscb.host://yscb.py` 執行 `audit_launcher_source()`，驗證純標準庫匯入（僅 `_delegate_to_microkernel` / `_lazy_open_kernel_session` / `_lazy_builtin_indices` 允許委派匯入 `core.{foundation,surface.cli,surface.bootstrap}`）、不可變模組／類別全域、頂層匯入（排除 `TYPE_CHECKING` 與平台條件標準庫守衛）、無未使用私有模組符號／類別方法，以及 `PY311_FSTRING_BACKSLASH`。
   - 對 `project://scripts/bootstrap_cabin.py`（若存在）執行語法與 `PY311_FSTRING_BACKSLASH` 檢核。

---

## 2. 確定性建置與三契約編譯 (`dev/builder.py`)

`dev build` 與 `dev release` 共用 `package_module_zip_bytes()` 執行純記憶體建置與打包，絕不於 `module.source://<mod>/` 寫入任何中繼產物。

```mermaid
flowchart TD
    A["package_module_zip_bytes"] --> B{"run_check?"}
    B -- "是" --> C["check_single_module (static_only=True)"]
    B -- "否" --> D["ctx.call(core.compile_contracts)"]
    C --> D
    D --> E["修剪走訪源碼 (排除內建 + .yscbignore + 既有契約檔)"]
    E --> F{"for_release?"}
    F -- "是" --> G["額外排除 tests/"]
    F -- "否" --> H["保留 tests/"]
    G --> I["序列化三份確定性契約 JSON"]
    H --> I
    I --> J["記憶體組裝 Zip (create_system=3, 2020-01-01, 0o644)"]
    J --> K{"for_release 且 > 20 MiB?"}
    K -- "是" --> L["拋 BUSINESS_FAILURE"]
    K -- "否" --> M["回傳 zip_bytes + SHA-256"]
```

| 構建面向 | 本地 `@build.zip` (`for_release=False`) | 正式 `<ver>.zip` (`for_release=True`) |
| :--- | :--- | :--- |
| 輸出路徑 | `module.build://<mod>/<ver>.build.zip` | `module.release://<mod>/<ver>.zip`（經唯讀穿隧） |
| 內建排除集 | `__pycache__`, `*.pyc`, `*.pyo`, `.git`, `.DS_Store`, `.pytest_cache`, `*.egg-info`, `.yscbignore`, `.changes` + `.yscbignore` 規則 | 同左，額外強制排除 `tests/` |
| 編譯三契約 | 必產 `tasks.index.json`；若有宣告則另產 `config.schema.json` 與 `contributes/_schema.json` | 同左（覆蓋並忽略源碼內任何同名殘留檔） |
| 體積上限 | 無硬上限 | 強制 ≤ `MAX_RELEASE_PACKAGE_BYTES`（`20 MiB`） |
| 舊檔清理安全性 | 僅於新包編譯封裝成功後，才依 `clean=not req.no_clean` 刪除同目錄舊檔 | 失敗時於 `finally` 刪除半成品並還原 `manifest.json` |

---

## 3. 二層隔離沙盒測試引擎與 Auto-Contract 2.0 (`dev/tester.py` & `dev/testing/`)

`dev test` 實作四階段兩段式（Parallel → Serial）隔離測試管線，將受測模組之最新 `@build` 產物與最小依賴閉包部署至 `cache://dev/sandboxes/<run_id>/`，並禁止裸跑繞過 Core 派發守門。

```mermaid
flowchart TD
    S1["Stage 1: 建置 @build 與模板配給\n(閉包依賴 + Tier 1 影子 venv)"] --> S2["Stage 2: 隔離 Discovery 子行程\n(--discover 解析三軸與 -k 表達式)"]
    S2 --> L{"--list?"}
    L -- "是" --> END1["立即回傳清單與元資料"]
    L -- "否" --> P1["Stage 3A: Parallel Phase\n(ThreadPoolExecutor 並發派發 Worker)"]
    P1 --> P2["Stage 3B: Serial Phase\n(Stress / Perf / Manual / 獨佔能力)"]
    P2 --> S4["Stage 4: 完整日誌落檔\ncache://dev/test-logs/<mod>_latest.log"]
    S4 --> G["守門檢核: 反零執行假綠 + --perf 0-skip"]
    G --> C["清理通過沙盒 + 全域滾動修剪\n(失敗保留 max_kept_sandboxes=3)"]
```

### 3.1 單模組閉包模板與影子 Tier 1 Venv (`dev/sandbox_provisioner.py`)

- **最小依賴閉包**：自宿主 `module://` 遞迴收集 `core` + 必填 `dependencies` + 已安裝之 `optional`，複製至模板 `.yscb/.modules/<dep>/` 時**跳過 `tests/`**，再將受測模組之 `@build.zip` 解包至 `.yscb/.modules/<mod>/`（同時將 `configurable/*.tmpl` 剝除 `.tmpl` 展開至 `.yscb/config/<mod>/`），並複製 `yscb.host://yscb.py` 與寫入隔離版 `yscb.config.json`。
- **條件式 Worker 沙盒克隆**：僅當執行單元包含需要 `TestRequirement.WORKSPACE` 之個案時，才從 `_template_<mod>` 複製獨立 Worker 沙盒；純 `LogicalTestFixture` 單元免拷貝工作台。
- **Tier 1 影子 Venv 投影**：透過授權內核任務 `core.env.list` 匹配閉包各群組已就緒的宿主 Tier 1 環境（若缺失即報 `ENV_BUILD_FAILED` 引導執行 `yscb env repair`），以 `fast_materialize_shadow_venv`（POSIX 零拷貝符號連結、Windows 複製執行檔與 DLL，降級回 `_NoSymlinkEnvBuilder`）與 `_yscb_host_venv.pth` 指向宿主 `site-packages`，並自動以該環境之直譯器啟動受測模組 Worker。
- **生命週期與滾動保留**：測試通過之 Worker 沙盒與 `_template_*`/`_meta` 即時刪除；失敗現場於全域層級依 `TestConfig.max_kept_sandboxes`（預設 3）滾動保留；`dev test --all` 全綠且非 `--keep-sandbox` 時自動清空歷史殘留。

### 3.2 三軸正交宣告、篩選表達式與三層測試基類 (`dev/testing/`)

| 正交軸 / 元件 | 核心定義 | 執行與裁決不變量 |
| :--- | :--- | :--- |
| **軸 1：測試軌道 (`TestKind`)** | `Logical`, `Contract`（日常預設）；`E2E`, `Stress`, `Performance`, `Manual`（`EXPLICIT_TEST_KINDS`） | 預設僅跑 `Logical + Contract`；重型軌道必由 `--e2e` / `--stress` / `--perf` / `--manual` / `--full` / `--all-scopes` 顯式開閘；`Stress`/`Performance`/`Manual` 自動鎖入 Serial Phase |
| **軸 2：環境能力 (`TestRequirement`)** | `WORKSPACE`, `ISOLATED_SANDBOX`, `CLEAN_ROOM`, `SUBPROCESS`, `VENV`, `NETWORK`, `SYMLINK`, `WINDOWS`, `POSIX` | 沿類別 MRO 與方法覆寫鏈取聯集；`CLEAN_ROOM \| VENV`（`EXCLUSIVE_REQUIREMENTS`）與 `@non_parallelizable` 自動鎖串行；`TestRequirementGate` 對 `Logical` 誤宣 `CLEAN_ROOM \| NETWORK \| VENV` 判 `FAIL`，對環境條件不足判 `SKIP` |
| **軸 3：超時與參數化** | `@test_timeout`, `@stress_test(timeout_ms=60000)`, `@parametrize` | 裝飾器順序無關；超時優先序為「方法 `@test_timeout` > 方法 `@stress_test` > 類別 `@test_timeout` > 類別 `@stress_test` > `default_timeout_ms`（30,000 ms）」；超時將通過測項轉為 `FAIL` |
| **`-k` 布林表達式 (`filter_expr.py`)** | 遞迴下降剖析器（零 `eval`/`ast.parse`） | 支援 `or` / `and` / `not` / `()`（優先序 `not > and > or`），僅獨立詞視為運算子（如 `order`/`android` 視為字面量 `TERM`） |
| **三層測試基類 (`fixtures.py`)** | `LogicalTestFixture`（層級 0）、`WorkspaceTestFixture`（層級 1）、`CleanRoomTestFixture`（層級 2） | 全三層於 `setUp()` 驗證 `YSCB_DEV_TEST_WORKER_CONTEXT_FILE`（禁裸跑）；攔截 `unittest.TestResult` 實現通過即刪、失敗保留；層級 1 `ISOLATED_SANDBOX` 單測自模板克隆專屬複本；層級 2 空白目錄呼叫 `run_yscb()` 自動注入 `--host-dir` 防宿主穿透 |

### 3.3 Worker 執行器與 Auto-Contract 2.0 (`worker.py` & `contract.py`)

- **Worker 啟動與 SDK 解析**：`dev/tester.py` 以 `-X utf8 -B -W error::ResourceWarning` 啟動 Worker，注入 `YSCB_TEST_SANDBOX=1`（未帶 `--network` 時另注 `YSCB_OFFLINE=1`）。`worker.py` 將沙盒 `.modules/<target>` 與 `core` 置入 `sys.path`（絕不回退掛載原始源碼樹），並於 `sys.meta_path` **尾部**掛載唯讀 `_SandboxSdkMetaFinder` 解析 `yscb.<mod>.sdk`（不搶佔 `ProtectedModuleLoader` 置頂權）。
- **資源洩漏與反假綠守門**：`_UnitTestResult` 透過 `unittest.TestSuite` 執行並掛載 `sys.unraisablehook` + `gc.collect()`；`dev/tester.py` Stage 4 另強制兩項門禁：① **反零執行假綠**（`executed == 0` 且無 `--allow-empty` 即失敗）；② **`--perf` 0-skip**（效能軌道若出現任何 `skipped` 即失敗）。
- **Auto-Contract 2.0 (`AutoContractTestCase`)**：標記 `@contract_test` 並繼承 `WorkspaceTestFixture`，除非傳入 `--no-contract` 否則自動納入日常測試，執行四項實機契約驗證：
  1. `test_manifest_v2_installed`：確認沙盒 `.modules/<mod>/manifest.json` 存在且符合 `schema_version == 2` 與模組 ID。
  2. `test_compiled_contracts_valid_json`：驗證 `tasks.index.json`（必有 `tasks` 陣列）及可選 `config.schema.json`、`contributes/_schema.json` 皆為嚴格 JSON 物件。
  3. `test_client_local_load_and_close_clean`：建立並關閉 `YscbClient.local`，斷言全程零 `ResourceWarning`。
  4. `test_public_cli_help_renders`：呼叫沙盒 `yscb --help`，且對具備 `exposure == "cli_and_sdk"` 任務之非 `core` 模組驗證 `yscb <mod> --help` 無錯渲染。

---

## 4. 宣告式變更集、唯讀穿隧與 `dev release` DAG 發布管線 (`dev/releaser.py`)

### 4.1 宣告式 `.changes/` 碎片與 `dev manifest` 穿隧編修

- **變更集碎片 Schema**：`dev change add` 於 `module.source://<mod>/.changes/<YYYYMMDDTHHMMSSZ>_<rand6>.json` 寫入獨立 JSON 檔，含 `bump`（`major | minor | patch | revision`，四旗標互斥必選一）、`urgency`（`critical | recommended | optional`，預設 `recommended`）、`summary`（非空單行無控制字元）與 `created_at`（UTC ISO-8601）。多分支並行開發零檔案衝突。
- **確定性單次折疊 (`_fold_changes`)**：無論累積幾筆碎片，單次發布僅遞增一次 `SemVer4`——取最高 `bump`（`major > minor > patch > revision`）、最高 `urgency`（`critical > recommended > optional`），並依檔名排序保序去重摘要後以 `"; "` 串接。
- **`manifest.json` 唯讀穿隧**：一般流程禁止直接改寫 `module.source://*/manifest.json`；日常欄位調整一律走 `dev manifest set`（刻意不提供 `version` 旗標）、`dev manifest dep`（嚴驗 `ModuleId`、`VersionConstraint` 與 `optional` 之 `{"version", "hint"}` 結構）與 `dev manifest pip`（嚴驗 PEP 503/440），透過 `ctx.vfs.write_text_through_readonly()` 原子寫入並自動恢復唯讀保護。

### 4.2 `dev release-check` 與 `dev release` DAG 交易管線

```mermaid
flowchart TD
    T["解析目標模組\n(單一或 --all 篩選含 .changes/ 之模組)"] --> DAG["compile_dag 依 dependencies + optional 拓撲排序\n(偵測依賴環即拋 BUSINESS_FAILURE)"]
    DAG --> DEP{"上游依賴是否失敗?"}
    DEP -- "是" --> SKIP["級聯略過下游模組並回報失敗"]
    DEP -- "否" --> GATES["發布前預檢 Gates\nGate 1 靜態+契約 / Gate 2 .changes/ / Gate 3 單調性 / 選配 Gate 4 測試"]
    GATES --> DRY{"--dry-run?"}
    DRY -- "是" --> PREVIEW["回傳預覽結果 (零磁碟異動)"]
    DRY -- "否" --> MUT["穿隧寫入升版後 manifest.json"]
    MUT --> PKG["package_module_zip_bytes(for_release=True)\n排除 tests/ 且 ≤ 20 MiB"]
    PKG --> WZIP["穿隧寫入 module.release://<mod>/<ver>.zip"]
    WZIP --> WIDX["穿隧更新 module.release://<mod>/index.json\n套用選配 ReleaseRetentionConfig 二維視窗"]
    WIDX --> COMMIT["不可逆提交點 (committed = True)\n提交前任一失敗 -> finally 刪半成品 zip 並還原 manifest.json"]
    COMMIT --> POST["提交後收尾: 刪 .changes/、刪超窗舊 zip\n發射 ordered DEV_MODULE_RELEASED_EVENT"]
    POST --> SYNC{"全部成功且 --sync-launcher?"}
    SYNC -- "是" --> LCH["穿隧複製 yscb.py 並產出 yscb.py.sha256"]
    SYNC -- "否" --> DONE["回傳 ReleaseModuleOutput"]
    LCH --> DONE
```

- **Gate 3 版號不可變與嚴格單調性**：`_collect_known_versions` 彙總 `index.json` 內所有歷史版本（含 `pruned` 與 `yanked`）與目錄中現存 `<ver>.zip`，要求折疊目標版號嚴格大於歷史最高版號且絕不重複。
- **雙軌 `index.json` 與事後修補 (`dev index-patch`)**：
  - 頂層欄位為 `module_id`、`description`、`versions`（僅含 `status == "active"` 且 `yanked == false` 之升冪清單）與 `releases`（依規範 `SemVer4` 升冪鍵值表，含 `version`/`sha256`/`status`/`dependencies`/`urgency`/`summary`/`yanked`/`released_at`）。
  - `dev index-patch` 可穿隧修改指定已發布版本之 `status`（`active`/`pruned`；切回 `active` 時強制驗證對應 `<ver>.zip` 仍存在）、`yanked`、`urgency`、`summary` 與 `--dep mod=constraint`（空值移除），並即時重算 `versions`。

---

## 5. `contributes/core.json` 唯讀空間與 `gated_allow_rules`

`dev` 透過 `yscb/source/dev/contributes/core.json` 向 Core 2.0 宣告三組核心能力，落實零特權硬編碼與受控低摩擦開發流：

| 貢獻區塊 | 宣告內容 | 執行期效果與安全語意 |
| :--- | :--- | :--- |
| `uri_schemes.module.release` | `target_uri = "yscb://release"` | 掛載 `module.release://` 獨立可寫發布空間，並將 `dev` 標記為原生提供模組 |
| `spaces.readonly` | `entries`: `["module.release://", "module.source://"]`<br>`include`: `["module.release://**", "module.source://*/manifest.json"]` | 透過 Core 唯讀保護機制阻擋一般任務與外部工具誤改已發布封包／帳本與模組清單（觸發 `READONLY_VIOLATION`）；僅宣告者 `dev` 可透過 `ScopedVfs.*_through_readonly()` 穿隧寫入並自動重鎖 |
| `gated_allow_rules` | `dev.install_local_build`: `^install(?: [a-z0-9_-]+@build)+(?: --force)?(?: --offline)?$`<br>`dev.release_dry_run`: `^dev release(?: [a-z0-9_-]+)?(?: --all)?(?: --all-scopes)? --dry-run(?: --sync-launcher)?(?: --with-tests)?$` | 僅在安裝 `dev` 模組時生效：將本機 `@build` 熱部署與零寫入 `dev release --dry-run` 預覽兩類受控子模式自動降級視同 `CONDITIONAL` 直通（免單次 `--approve=<token>`）；正式安裝遠端版本、正式 `dev release`、`dev change clear` 與 `dev index-patch` 仍維持嚴格 `GATED` 守門 |
