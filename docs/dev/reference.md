---
doc_type: "coding.reference"
status: "active"
source_paths:
  - "yscb/source/dev/module_entry.py"
  - "yscb/source/dev/sdk.py"
  - "yscb/source/dev/contributes/core.json"
  - "yscb/source/dev/dev/checker.py"
  - "yscb/source/dev/dev/testing/__init__.py"
  - "yscb/source/dev/dev/testing/assertions.py"
  - "yscb/source/dev/dev/testing/fixtures.py"
  - "yscb/source/dev/dev/testing/requirements.py"
  - "yscb/source/dev/dev/testing/sandbox.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./toolchain.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-31"
---

# `dev 2.0` 精確查表規格 (`reference`)

本手冊彙整 `dev 2.0` 的 14 支 CLI 指令與完整旗標、47 條 `dev check` 規則代碼、`DevConfig` 強型別組態、`dev.testing` 公開測試 API、`check_validators` 擴充點與 `yscb.dev.sdk` 契約清單。行為語意詳見 [下游規格書](./spec.md)。

---

## 1. CLI 指令與完整旗標矩陣

14 支模組生命週期 CLI 任務均採 `DispatchMode.COLD_ONLY`（於獨立冷進程執行，避免與常駐 Daemon 爭用沙盒／WAL 狀態），公開常數定義於 `yscb/source/dev/sdk.py`：

| CLI 指令 | `TaskId` / `TaskRef` | 安全級別 | 位置引數與選項旗標（含短旗標與預設值） |
| :--- | :--- | :---: | :--- |
| `dev create` | `dev.create` (`DEV_CREATE_REF`) | `CONDITIONAL` | `<name>`；`--desc <str>`（預設 `""`） |
| `dev check` | `dev.check` (`DEV_CHECK_REF`) | `SAFE` | `[name]`；`--all` / `-a`、`--static-only`、`--strict` |
| `dev build` | `dev.build` (`DEV_BUILD_REF`) | `CONDITIONAL` | `[name]`；`--all` / `-a`、`--release`、`--no-clean`（`--release` 時忽略，絕不清理 `module.release://`）、`--no-check` |
| `dev test` | `dev.test` (`DEV_TEST_REF`) | `SAFE` | `[name]`；`--all` / `-a`、`--e2e`、`--stress`、`--perf`、`--manual`、`--full`、`--all-scopes`、`--network`、`--filter` / `-k <expr>`、`--list`、`--no-contract`、`--no-build`、`--no-check`、`--jobs` / `-j <int>`（預設 `0`）、`--sequential`、`--timeout <float>`、`--keep-sandbox`、`--max-failures <int>`（預設 `10`）、`--verbose` / `-v`、`--allow-empty` |
| `dev change add` | `dev.change.add` (`DEV_CHANGE_ADD_REF`) | `CONDITIONAL` | `<name>`；`--summary` / `-m <str>`（必填非空）；互斥群組 `bump_level` 必選一：`--major` / `--minor` / `--patch` / `--revision`；`--urgency <critical\|recommended\|optional>`（預設 `recommended`） |
| `dev change list` | `dev.change.list` (`DEV_CHANGE_LIST_REF`) | `SAFE` | `[name]`（省略時列出所有含待發布 `.changes/` 之源碼模組） |
| `dev change clear` | `dev.change.clear` (`DEV_CHANGE_CLEAR_REF`) | `GATED` | `<name>` |
| `dev manifest show` | `dev.manifest.show` (`DEV_MANIFEST_SHOW_REF`) | `SAFE` | `<name>` |
| `dev manifest set` | `dev.manifest.set` (`DEV_MANIFEST_SET_REF`) | `CONDITIONAL` | `<name>`；`--description <str>`、`--entry <str>`、`--venv-group <str>`、`--clear-venv-group`、`--eager-warmup` / `--no-eager-warmup`、`--onboarding <str>`（可重複） |
| `dev manifest dep` | `dev.manifest.dep` (`DEV_MANIFEST_DEP_REF`) | `CONDITIONAL` | `<name> <dep_module> [constraint]`；`--optional`、`--hint <str>`、`--remove` |
| `dev manifest pip` | `dev.manifest.pip` (`DEV_MANIFEST_PIP_REF`) | `CONDITIONAL` | `<name> <package> [constraint]`；`--remove` |
| `dev release-check` | `dev.release_check` (`DEV_RELEASE_CHECK_REF`) | `SAFE` | `[name]`；`--all` / `-a`、`--with-tests`、`--all-scopes` |
| `dev bump` | `dev.bump` (`DEV_BUMP_REF`) | `GATED`\* | `[name]`；`--all` / `-a`、`--dry-run`、`--with-tests`、`--all-scopes`、`--sync-launcher`（\*合規 `--dry-run` 由 `gated_allow_rules` 降級為 `CONDITIONAL` 直通） |
| `dev index-patch` | `dev.index_patch` (`DEV_INDEX_PATCH_REF`) | `GATED` | `<name>`；`--ver <SemVer4>`（必填）、`--status <active\|pruned>`、`--yanked` / `--no-yanked`、`--urgency <critical\|recommended\|optional>`、`--summary <str>`、`--dep <mod=constraint>`（可重複，`mod=` 移除） |

> [!NOTE]
> 除上表 14 支 CLI 指令外，`DevModule` 另註冊 1 支非 CLI 健檢探針任務 `dev.health_check`（`SAFE`、`HYBRID`），由 `contributes/core.json` 之 `health_checks.source_hygiene` 掛接供 `yscb doctor` 並發聚合。

---

## 2. `dev check` 47 條規則代碼查表

所有 47 條 `KNOWN_RULE_IDS` 預設嚴重度均為 `FAIL`，可透過 `config://dev` 宣告式覆寫為 `FAIL` / `WARN` / `OFF` 或檔案 glob 豁免：

| 類別 | 數量 | 精確規則代碼 (`KNOWN_RULE_IDS`) | 觸發條件摘要 |
| :--- | :---: | :--- | :--- |
| `MANIFEST` | 1 | `MANIFEST_INVALID` | `manifest.json` 缺漏、非合法 JSON、非 12 鍵閉集、`schema_version != 2`、非法 `ModuleId`/`SemVer4`/`dependencies`/`optional`/`pip_dependencies`/`venv_group` 或 `entry` 不存在 |
| `STRUCTURE` | 10 | `LEGACY_HOOK_FILE`, `STALE_CONTRACT_ARTIFACT`, `SCATTERED_CONFIG_FILE`, `INVALID_CONFIGURABLE_FILE`, `LEFTOVER_TEMP_FILE`, `TEST_BASE_CLASS_VIOLATION`, `MODULE_README_MISSING`, `DOCS_PATH_POLLUTION`, `DOCS_INTERNAL_TAG_POLLUTION`, `LOCALE_JSON_INVALID` | 1.x `scripts/hook.*.py`；源碼殘留三契約檔；根目錄散落 `config.*.json(.tmpl)`；非法 `configurable/` 檔名或損毀 JSON；`.tmp`/`.bak`/`.orig`/`~` 暫存檔；`tests/test_*.py` 直承 `unittest.TestCase`；缺漏或空白根 `README.md`；模組 `.md` 硬編碼內部源碼路徑；下游模組文檔外洩 `FR`/`EC`/`NFR`/`DR`/`REV`/`DN` 標籤；損毀 `locales/*.json` |
| `IMPORT` | 6 | `FORBIDDEN_CORE_IMPORT`, `INVALID_YSCB_SDK_IMPORT`, `CROSS_MODULE_SOURCE_IMPORT`, `UNDECLARED_THIRD_PARTY_IMPORT`, `FORBIDDEN_PICKLE_IMPORT`, `SDK_PURITY_VIOLATION` | 匯入非 `core.surface.sdk(.advanced)` 之 `core.*`；匯入未宣告依賴之 `yscb.<mod>.sdk` 或非 `.sdk` 路徑；直導兄弟模組源碼包；匯入未於 `pip_dependencies` 宣告之第三方套件（Tier 0 禁任何第三方）；匯入 `pickle`/`_pickle`；`sdk.py`/`sdk/*.py` 含相對匯入或內部依賴 |
| `QUALITY` | 13 | `SYNTAX_ERROR`, `PY311_FSTRING_BACKSLASH`, `SYMTABLE_UNDEFINED`, `SYMTABLE_UNUSED_LOCAL`, `UNUSED_OR_DUPLICATE_IMPORT`, `DUPLICATE_DEF`, `MUTABLE_DEFAULT_ARG`, `FORBIDDEN_ANY`, `FORBIDDEN_TYPE_IGNORE`, `FORBIDDEN_ASSERT`, `FORBIDDEN_PRINT`, `FORBIDDEN_PROCESS_CACHE`, `FORBIDDEN_DYNAMIC_REFLECTION` | 語法錯誤或 `SyntaxWarning`；Python 3.11 f-string 表達式含反斜線；`symtable` 未定義／未使用區域變數；未用或重複匯入；同作用域重複定義；可變預設參數；使用 `Any`、`# type: ignore`、`assert`、`print`、`@lru_cache`/`@cache` 或 `eval`/`exec`/`getattr`/`setattr`/`delattr`/`__import__` |
| `ISOLATION` | 12 | `FORBIDDEN_IMPLICIT_CWD`, `FORBIDDEN_SYS_PATH_MUTATION`, `FORBIDDEN_OS_ENVIRON`, `FORBIDDEN_RAW_OPEN`, `FORBIDDEN_OS_PATH`, `FORBIDDEN_HOST_PATHLIB`, `FORBIDDEN_SUBPROCESS`, `FORBIDDEN_THREADING_LOCK`, `FORBIDDEN_UNMANAGED_THREAD`, `FORBIDDEN_DAEMON_KILLER`, `FORBIDDEN_GLOBAL_STMT`, `LAUNCHER_STATIC_VIOLATION` | 隱式 CWD（`getcwd`/`chdir`/`abspath`/`Path.cwd()`）；修改 `sys.path`；存取 `os.environ`；裸 `open()` / `os.path` / `pathlib.Path`；裸 `subprocess`；`threading.Lock/RLock/Semaphore`；非受管執行緒／行程池；`sys.exit`/`os._exit`/`input`/`signal.signal`/`importlib.reload`/裸 `except:`；`global` 陳述式；`yscb.py` 啟動器靜態違規 |
| `CONTRACT` | 5 | `CONTRIBUTES_JSON_INVALID`, `CONTRIBUTES_SCHEMA_VIOLATION`, `CONTRACT_COMPILE_FAILED`, `EXTERNAL_VALIDATOR_ERROR`, `INVALID_ONBOARDING_COMMAND` | `contributes/*.json` 語法錯誤；違反目標模組 `contributes/_schema.json`；`core.compile_contracts` 編譯失敗；外部 `check_validators` 載入或執行失敗；`manifest.json:onboarding` 指令與模組已編譯 CLI 指令集不符 |

---

## 3. 強型別組態契約 (`DevConfig` / `config://dev`)

| 組態鍵路徑 | 型別 | 預設值 | 校驗與行為約束 |
| :--- | :--- | :--- | :--- |
| `check.rule_overrides` | `Mapping[str, Mapping[str, tuple[str, ...]]]` | 預設含 `"dev"` 6 條橋接規則豁免 | 模組 ID 不可為保留非模組名；規則 ID 須屬 `KNOWN_RULE_IDS`；路徑為區段級 POSIX glob，禁 `..` 與 `\` |
| `check.rule_severities` | `Mapping[str, str]` | `{}` | 鍵須屬 `KNOWN_RULE_IDS`；值僅限 `"FAIL"` / `"WARN"` / `"OFF"` |
| `test.max_kept_sandboxes` | `int` | `3` | 須 `>= 1`（非 `bool`）；控制 `cache://dev/sandboxes/` 全域失敗現場留存上限 |
| `test.default_timeout_sec` | `float` | `300.0` | 須有限且 `>= 0.0`；`0` 表示關閉單 Worker 硬超時（映射 `86400.0` 秒） |
| `test.default_jobs` | `int` | `0` | 須 `>= 0`；`0` 表示自動 `min(max(1, cpu_count), 8)`，`1` 為純串行 |
| `release.retention.max_revisions_per_triplet` | `Optional[int]` | `None` | `null` 或 `>= 1` 之整數；控制每個 `major.minor.patch` 保留之最新 `active` 修訂數 |
| `release.retention.max_triplets` | `Optional[int]` | `None` | `null` 或 `>= 1` 之整數；控制每個模組保留之最新 `major.minor.patch` 組數 |

---

## 4. `dev.testing` 公開測試 API 查表 (`from dev.testing import ...`)

### 4.1 三層測試基類 (`fixtures.py`) 與沙盒 DTO (`sandbox.py`)

| 基類 / DTO | 層級與預設能力 | 核心方法與屬性 |
| :--- | :--- | :--- |
| `LogicalTestFixture` | 層級 0（零沙盒複製，`default_timeout_ms = 30_000`） | `self.temp_dir`（通過自動刪除、失敗保留）；內建 `assert_outcome_ok`、`assert_outcome_error`、`assert_yscb_error`、`assert_cli_ok`、`assert_cli_fail`、`assert_dataclass_equal` |
| `WorkspaceTestFixture` | 層級 1（`@requires(WORKSPACE)`；加 `ISOLATED_SANDBOX` 單測專屬複製） | `self.sandbox`（`SandboxEnv`：`root_dir` / `host_dir` / `yscb_root` / `project_dir` / `provider_dir`）；`client(*extra_modules)`（自動註冊 `addCleanup(close)`）、`run_cli(args, *, timeout_sec=60.0, env=None, cwd=None)`、`set_module_config(module_id, data, *, local=False)`、`create_mock_source_module(...)`、`create_mock_package(...)` |
| `CleanRoomTestFixture` | 層級 2（`@e2e_test` + `@requires(CLEAN_ROOM \| SUBPROCESS)`） | `self.clean_room`（`CleanRoomEnv`：`root_dir` / `launcher_script` / `built_archives`）；`run_yscb(args, *, cwd=None, timeout_sec=120.0, env=None)`（自動注入 `--host-dir` 防宿主穿透） |
| `AutoContractTestCase` | `@contract_test` + `WorkspaceTestFixture` | 內建 4 項契約測試：`test_manifest_v2_installed`、`test_compiled_contracts_valid_json`、`test_client_local_load_and_close_clean`、`test_public_cli_help_renders` |
| `CliRunResult` | CLI 子行程執行結果 DTO | `returncode`、`stdout`、`stderr`、`duration_ms`、`timed_out`、`argv` |

### 4.2 三軸宣告裝飾器、能力旗標與輔助原語 (`requirements.py`)

| 符號 | 簽名 / 枚舉值 | 用途與語意 |
| :--- | :--- | :--- |
| `TestKind` | `LOGICAL`, `CONTRACT`, `E2E`, `STRESS`, `PERFORMANCE`, `MANUAL` | 軌道分類（後四者為 `EXPLICIT_TEST_KINDS`；後三者為 `SERIAL_TEST_KINDS`） |
| `TestRequirement` | `NONE`, `WORKSPACE`, `ISOLATED_SANDBOX`, `CLEAN_ROOM`, `SUBPROCESS`, `VENV`, `NETWORK`, `SYMLINK`, `WINDOWS`, `POSIX` | 沿 MRO 與覆寫鏈取聯集；`CLEAN_ROOM \| VENV` 為 `EXCLUSIVE_REQUIREMENTS`（強制串行）；`Logical` 宣告 `CLEAN_ROOM \| NETWORK \| VENV` 判 `FAIL` |
| 軌道裝飾器 | `@logical_test`、`@contract_test`、`@e2e_test(reason=...)`、`@stress_test(timeout_ms=60000, reason=...)`、`@perf_test(reason=...)`、`@manual_test(reason=...)` | 可套用於類別或方法；順序無關 |
| 排程／超時／參數化 | `@requires(TestRequirement.*)`、`@non_parallelizable(reason="")`、`@test_timeout(timeout_ms)`、`@parametrize(argnames, argvalues, ids=None)` | `argnames` 支援逗號分隔字串或序列；類別載入期展開為獨立 `test_*` 方法 |
| 壓測／效能／篩選 | `StressTestGuard.run_concurrent(fn, workers=4, iterations=10)`、`PerformanceAssert.{measure_ms, assert_faster_than, assert_p95_under}`、`compile_filter_expr` / `match_filter_expr` | 並發壓測錯誤彙總、效能 P95 斷言與 `-k` 布林表達式匹配 |

### 4.3 強型別獨立斷言函式 (`assertions.py`)

| 函式 | 關鍵參數與回傳 |
| :--- | :--- |
| `assert_outcome_ok(case, outcome, msg="")` | 斷言 `outcome.ok` 並解包回傳強型別結果值 |
| `assert_outcome_error(case, outcome, expected_code=None, *, contains=None, msg="")` | 斷言失敗並檢核 `ErrorCode` 與訊息子字串，回傳 `ErrorDetail` |
| `assert_yscb_error(case, fn, expected_code=None, *, contains=None)` | 執行 `fn()` 並斷言拋出 `YscbError`，回傳例外實例 |
| `assert_raises_yscb_error(case, expected_code=None, *, contains=None)` | 上下文管理器版 `YscbError` 斷言，捕捉實例置於回傳清單 `[0]` |
| `assert_cli_ok(case, result, *, stdout_contains=None, msg="")` | 斷言退出碼 `0`、未逾時且選配檢核 `stdout` |
| `assert_cli_fail(case, result, *, expected_exit=None, stderr_contains=None, msg="")` | 斷言非零退出碼並選配檢核精確退出碼與 `stderr` |
| `assert_dataclass_equal(case, actual, expected, *, ignore_fields=(), msg="")` | 同型 `@dataclass` 逐欄位比對並回報結構化差異 |

---

## 5. 擴充點 (`check_validators`) 與領域事件 (`DEV_MODULE_RELEASED_EVENT`)

- **擴充點 `check_validators`**（`DEV_EXTENSION_POINTS`，`MergeStrategy.EXTEND`）：
  - 下游模組於 `contributes/dev.json` 宣告 `check_validators: [{"task_id": "<mod>.<task>", "trigger_contributes_targets": ["<target>"]}]`（`CheckValidatorContribution`；`trigger_contributes_targets` 留空表示對所有源碼模組觸發）。
  - `dev check`（非 `--static-only`）以 `CheckValidatorInput(module_id, source_root_uri, contributes_targets, tasks_index=...)` 呼叫目標任務（透傳當輪已編譯之 `tasks_index` 避免外部驗證器重複編譯契約），消費其回傳 `CheckValidatorOutput(findings: tuple[CheckFinding, ...])` 並套用專案覆寫策略。
- **有序領域事件 `DEV_MODULE_RELEASED_EVENT`**（事件名 `"dev.module_released"`，`ordered=True`）：
  - 載荷 `ModuleReleasedEventPayload` 欄位：`module_id`、`old_version`、`new_version`、`zip_uri`、`index_uri`、`sha256`、`urgency`、`summary`、`pruned_versions`。
