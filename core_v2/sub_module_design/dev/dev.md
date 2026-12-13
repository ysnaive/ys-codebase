# 子模組架構設計規格：`dev 2.0`（模組開發工具鏈、靜態憲法守門與二層部署導向測試框架）

> **所屬功能域**：`獨立開發工具鏈模組 (core_v2/source/dev/)`
> **模組類型**：`Tier 0`（100% Python 3.11+ 標準庫，零第三方依賴）
> **依賴上限（Allowed Imports）**：`core.surface.sdk`、`core.surface.sdk.advanced`（純下游統一邊界，零內部 `core.*` 豁免；僅依賴 Python 3.11+ 標準庫）
> **狀態**：`Incremental Active Draft — Stage 4 Landed (yscb.dev.sdk Public Surface + dev check 34 Rules + Self-Hosted dev test dev)`

---

## 1. 定位與從 `dev 1.x` 到 `dev 2.0` 的核心演化

`dev 2.0` 承接 1.x 的腳手架、合規檢查、打包建置、測試執行與發布流水線職責，並針對 1.x 的歷史痛點進行根因重構：

| 維度 | `dev 1.x` 作法 | `dev 2.0` 設計方向 |
| :--- | :--- | :--- |
| **測試環境本質** | `op-mksb` 將宿主 `.modules/`、`source/`、`config/` 硬拷貝並以 Junction 掛載 `.venv`（測的是開發機副本） | 分化為**「共用沙盒 `@build` 邏輯測試」**與**「乾淨目錄從零部署 E2E 測試」**兩層，達成真正的部署驗收 |
| **測試前置自治** | 動態掃描 `scripts/hook.dev.py` | **徹底廢除 `hook.*.py`**，獨立部署測試改由下游／模組宣告真實建置與組態指令 |
| **失敗保留判定** | 測試方法結尾強制手寫 `self.mark_passed()` | **正式淘汰 `mark_passed()`**；統一由標準庫 `unittest.TestResult` 掛鉤判定成功／失敗並決定是否保留現場 |
| **測試底座依賴** | 標準庫 `unittest` | **維持 100% 純標準庫 `unittest`** 保住 `dev` 的 Tier 0 零依賴特性（輔以輕量參數化與 dataclass diff helper）；層級 2 允許下游透過測試指令自行呼叫外部測試工具（如 `pytest`） |
| **靜態守門範圍** | 8 步模組結構與 CLI 契約檢查 | **吸收升級現有 `Gate 0`**：區分 `core` 內核憲法模式與下游業務模組模式，並納入 `YSCB_*` / `_YSCB_*` 環境變數守門 |
| **版本與發布帳本** | 四段式 `Major.Minor.Patch.Revision` + `index.json` 雙軌帳本（`versions` 3-Revision 視窗 + `releases` 全歷史防回退） | **完整繼承**，並於 `dev build` 新增靜態編譯 `tasks.index.json` 供 `core.surface.cli` 毫秒啟動 |

---

## 2. 四大核心支柱雛型 (Core Pillars)

### 2.1 `dev check 2.0`（統一無特例通用靜態憲法與契約守門器）
採與 `config://core` `vfs_access` 一致之「統一無特例」哲學，對所有模組一視同仁，引擎內嚴禁硬編碼任何模組名稱豁免；所有規則預設皆為 `FAIL`，並透過 `DevModule.config_type = DevConfig`（`config://dev`：`check.rule_overrides` 檔案級 POSIX glob 豁免、`check.rule_severities` 嚴重度覆寫 `FAIL`/`WARN`/`OFF`，模板預設為空 `{}`）集中宣告審計例外：
1. **A. Manifest 與結構 (`MANIFEST` / `STRUCTURE`)**：驗證 `manifest.json` v2 12 鍵閉集、`id == 目錄名`、`SemVer4`、保留系統 ID、`entry` 合法存在與依賴/PEP440 語法；禁 1.x `scripts/hook.*.py` 與源碼內殘留手寫編譯產物（`tasks.index.json`、`config.schema.json`、`contributes/_schema.json`）；攔截根目錄散落設定檔（`SCATTERED_CONFIG_FILE`）、`configurable/` 非標準檔名或損毀 JSON（`INVALID_CONFIGURABLE_FILE`）、殘留暫存檔（`LEFTOVER_TEMP_FILE`）、`docs/**/*.md` 硬編碼 `project://source/`（`DOCS_PATH_POLLUTION`）與 `tests/**/test_*.py` 直接繼承 `unittest.TestCase`（`TEST_BASE_CLASS_VIOLATION`）。
2. **B. 統一跨模組匯入邊界 (`IMPORT`)**：自身內部套件與自身公開 SDK（`yscb.<self>.sdk`）自由匯入，跨模組僅允許公開 SDK（`yscb.<dep>.sdk` 且 `<dep>` 宣告於 `dependencies`/`optional`；非 `core` 模組匯入 `core.*` 僅允許 `core.surface.sdk` 與 `core.surface.sdk.advanced`）；Tier 0 禁未宣告第三方套件；禁 `pickle`。
3. **C. 語法、型別與反模式 (`QUALITY`)**：`ast.parse`（含 0 `SyntaxWarning`）、`symtable` 零未定義符號與未使用局部變數、禁重複/未使用頂層 import、重複函式定義、可變預設參數、禁 `Any`、`# type: ignore`、裸 `assert`、裸 `print()`、`@lru_cache`/`@cache` 與動態反射（`eval`/`exec`/`__import__`/`getattr`/`setattr`/`hasattr`/`delattr`/`vars`/`dir`/`__dict__`）。
4. **D. 隱式狀態與宿主隔離 (`ISOLATION`)**：禁 `os.getcwd`/`chdir`/`.abspath()`/`Path.cwd()`、`sys.path` 寫入、`os.environ`/`getenv`/`putenv`/`unsetenv`、裸 `open()`、`os.path`、`pathlib.Path`（放行純路徑 `PurePath`/`PurePosixPath`/`PureWindowsPath`）、`subprocess` 與 `threading.Lock`/`RLock`。
5. **E. 契約可編譯性 (`CONTRACT`)**：預設呼叫 `core.compile_contracts` 驗證最新源碼契約可編譯（`--static-only` 可略過子行程編譯）；`tests/**` 目錄僅執行語法檢核（豁免 B/C/D）；`dev build` 預設於打包前自動預跑 `dev check --static-only`（附 `--no-check` 略過）。

### 2.2 `dev test 2.0`（對標 YsLib 三軸正交宣告 + 二層隔離沙盒 + 兩段平行／串行引擎）

全層強制啟用 `-X utf8 -B -W error::ResourceWarning`、`sys.unraisablehook` 析構洩漏攔截、公開沙盒鍵 `YSCB_TEST_SANDBOX=1`（非 `--network` 另帶 `YSCB_OFFLINE=1`）與三層基類強制 `dev test` 派發守門（禁止裸跑繞過 Core 守門，徹底淘汰 `mark_passed()` 與 `scripts/hook.*.py`）：

1. **三軸正交宣告系統（`from dev.testing import ...`）**：
   - **軸 1（種類與 `Explicit` 軌道防火牆）**：日常預設軌道僅跑 `@logical_test` + `@contract_test`（含 Auto-Contract 2.0）；`@e2e_test`、`@stress_test`、`@perf_test`、`@manual_test` 均為 `Explicit=True` 預設排除（CLI 支援 `--e2e` / `--stress` / `--perf` / `--manual` / `--full` / `--all-scopes` / `--network`），且 `Stress` / `Performance` / `Manual` 自動鎖串行。
   - **軸 2（環境能力聯集與門禁）**：`@requires(TestRequirement.*)` 沿 MRO 與覆寫鏈聯集；`TestRequirementGate` 對純 `Logical` 宣告重型需求（`CLEAN_ROOM`/`NETWORK`/`VENV`）判架構衝突 `FAIL`，對宿主缺能力判優雅 `SKIP`；獨佔能力（`CLEAN_ROOM`/`VENV`）或 `@non_parallelizable` 自動鎖串行且與裝飾器順序無關。
   - **軸 3（分層超時與參數化）**：方法 `@test_timeout` > 方法 `@stress_test` > 類別 `@test_timeout` > 類別 `@stress_test` > `default_timeout_ms`（30,000ms），`@test_timeout(0)` 停用超時；`@parametrize` 於 `LogicalTestFixture.__init_subclass__` 延遲展開為 `test_<name>[<id>]` 並無損繼承外層元資料。
2. **三層測試基類與 Auto-Contract 2.0**：
   - `LogicalTestFixture`（無工作台沙盒、僅輕量 `temp_dir`、強型別斷言、`StressTestGuard`、`PerformanceAssert`）；
   - `WorkspaceTestFixture`（層級 1 閉包模板 + `@build.zip` 工作台沙盒、`ISOLATED_SANDBOX` 單測複本、`client()`/`run_cli()`/`set_module_config()`/`create_mock_source_module()`/`create_mock_package()`）；
   - `CleanRoomTestFixture`（層級 2 100% 空白目錄 E2E、`run_yscb()`）；
   - `AutoContractTestCase`（installed `manifest.json` v2 + `tasks.index.json`/Schema JSON + `YscbClient.local` 0 `ResourceWarning` + `--help` 渲染）。
3. **四階段兩段平行／串行引擎與輸出節流**：
   - Stage 1 自動 `dev build` + `cache://dev/sandboxes/<run_id>/_template_<mod>/` 閉包模板 -> Stage 2 隔離 Discovery（`--list` 提早返回）-> Stage 3 Parallel Phase（僅含 `WorkspaceTestFixture`/Auto-Contract 之單元複製模板）+ Serial Phase -> Stage 4 完整日誌落檔至 `cache://dev/test-logs/<target>_latest.log`、滾動保留 3 份失敗沙盒（`--all` 全綠清空）、反零執行假綠守門與 `--perf` 0-skip 守門。

### 2.3 `dev build 2.0` & `dev release 2.0`
* `dev build`：靜態掃描並編譯 `tasks.index.json`，產出本機開發驗證包 `@build.zip`（供層級 1/2 測試與本機 Dogfooding）。
* `dev release` / `dev bump-*`：延續四段版號、`index.json` 雙軌帳本（防版本倒退）與事後修補保護。

---

## 3. 分期推進策略 (Phased Delivery)

* **Phase 1（僅依賴 Wave 1.1 內核）**：待以下未決細節討論完成後，可先抽離 `dev.checker` 雛型與輕量 `dev.testing` 雛型進行概念驗證。
* **Phase 2（待 Wave 1.2 補齊 `metadata`、`packaging`、`surface.cli` 與 `core_v2/yscb.py` 後）**：正式接軌 `dev build`（`tasks.index.json`）、層級 1 `@build` 自動部署、層級 2 CI 獨立沙盒與 `dev create / release`。

---

## 4. 待深入討論與延後定案項目 (Open Design Questions)

以下項目刻意保持開放，**尚未凍結定案**，將於後續設計討論與 CI 格式規劃時逐一拍板：

1. **層級 1 `unittest` 開發體驗細部設計**：
   - 共用沙盒之具體生命週期、唯讀防護邊界與 `@build` 增量更新策略。
   - `dev.testing` 擬內建之標準庫 helper 集合（如參數化裝飾器、`dataclass` diff 斷言、`YscbClient.local` 測試基類 API 與 Auto-Contract 2.0 清單）。
2. **層級 2 獨立部署測試與 CI 宣告格式（延後至設計 CI 格式時一併拍板）**：
   - 下游建置指令與測試指令的宣告檔格式（檔名、Schema、變數佔位符與跨平台 `argv` 規範）。
   - Tier 1 重型依賴模組（如 `ast` / `knowledge-db`）在乾淨沙盒內的本地 wheel/env 快取透傳與 `--cold-network` 切換策略。
3. **既有 `core_v2/tests/` 整合時機**：
   - `test_gate0.py` 規則抽入 `dev.checker` 的切分方式，以及既有分域測試套件（`foundation_fs` / `surface_sdk` / `runtime_daemon` / `rc_e2e`）與 `dev test core` 的接軌邊界。


## Frozen Pre-M05 Contract Notes

- **Status Alignment**: Stage 1 (`sub_01`), Stage 2 (`sub_02_dev_check_v2`), Stage 3 (`sub_03_dev_test_v2_engine_and_fixtures`), & Stage 4 (`sub_04_dev_self_tests_onboarding`) landed: `core_v2/source/dev/` (`2.0.0.0`, Tier 0, pure SDK facade) exposes pure-contract `sdk.py` (`yscb.dev.sdk` with `DEV_{CREATE,CHECK,BUILD,TEST}_REF` and public DTOs), `dev create`, `dev check` (34 universal zero-special-case A~E rules including file placement and test base class governance), `dev build`, `dev test` + `dev.testing` (with read-only worker `sys.meta_path` SDK shim), and full self-hosted `core_v2/source/dev/tests/` (retiring transitional `core_v2/tests/test_dev_{build_create,check}.py`). Next: `sub_05` (`core` test migration & retiring `core_v2/tests/`) and `sub_06` (`dev release` & Active Living Spec promotion).
- **`contributes/dev.json` Test/Check Extension Namespace**: `manifest.json` strictly enforces its closed 12-key top-level schema (`CONFIG_INVALID` on unknown keys); downstream test/check metadata for `core.dev` is contributed via `contributes/dev.json` (and project overrides in `config/dev/contribute.json`) once M05 activates `core.dev`.
- **`TaskRef` Callback Boundary**: Cross-task callbacks in `core.dev` must pass serializable `TaskRef` (`ModuleId` + task name) identifiers rather than live Python callables so Tier-1 isolated worker boundaries remain strictly serializable.
