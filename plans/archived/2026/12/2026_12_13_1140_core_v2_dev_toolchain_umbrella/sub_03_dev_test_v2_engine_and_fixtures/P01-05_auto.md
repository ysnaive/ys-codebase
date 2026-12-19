# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Dev 2.0 Test 引擎與 TestFixture 工具集 (`sub_03_dev_test_v2_engine_and_fixtures`)  
> 建立日期：2026-12-13  
> 所屬主計畫：2026_12_13_1140_core_v2_dev_toolchain_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | Core `YSCB_TEST_SANDBOX` 公開橋接 | 於 `core.foundation.primitives` 定義 `PUBLIC_TEST_SANDBOX_ENV_KEY = "YSCB_TEST_SANDBOX"` 並納入 `PUBLIC_ENV_ALLOWLIST`；於 `core.foundation.proc` 提供 `is_test_sandbox_active(env=None)` 雙相容 `YSCB_TEST_SANDBOX` 與 `_YSCB_TEST_SANDBOX`；更新 `factory.py`、`entrypoint.py`、`update_checker.py`、`profiler.py` 與 `foundation.md` 活規格 1:1 對齊；`_YSCB_*` 維持 100% 封鎖於 `ctx.run_process`。 | P0 | [P00:DR-05] |
| **FR-02** | 三軸正交測試宣告與門禁 (`dev.testing.requirements`) | 提供對標 YsLib 之 `TestKind`、`TestRequirement(IntFlag)`、`EXCLUSIVE_REQUIREMENTS = CLEAN_ROOM \| VENV`、`HEAVY_LOGICAL_CONFLICT_REQUIREMENTS = CLEAN_ROOM \| NETWORK \| VENV`、`TestMetadata`、三軸順序無關裝飾器（`@logical_test`/`@contract_test`/`@e2e_test`/`@stress_test`/`@perf_test`/`@manual_test`、`@requires`、`@non_parallelizable`、`@test_timeout`、`@parametrize`）、`resolve_test_metadata`（MRO + 覆寫鏈能力聯集、獨佔能力或 `Stress`/`Performance`/`Manual` 自動鎖串行、分層超時優先鏈與 `<= 0` 停用）、`TestRequirementGate`（純 Logical 衝突 FAIL、缺能力 SKIP）、`StressTestGuard` 與 `PerformanceAssert`。 | P0 | [P00:DR-02], [P00:DR-03] |
| **FR-03** | 三層測試基類與強制 `dev test` 派發守門 (`dev.testing.{sandbox,assertions,fixtures}`) | 實作 `LogicalTestFixture`（輕量 `temp_dir`、`TestRequirementGate`、分層超時驗證、`gc.collect()` `ResourceWarning` 檢核、強型別斷言方法）、`WorkspaceTestFixture`（層級 1 閉包沙盒、`client()`/`run_cli()`/`set_module_config()`/`create_mock_source_module()`/`create_mock_package()`、`ISOLATED_SANDBOX` 單測複本）、`CleanRoomTestFixture`（層級 2 空白目錄 E2E、`run_yscb()`）。三層基類於 `setUp` 一律驗證 `dev test` Worker 派發上下文，缺席即拋 `SandboxSecurityError`；完全淘汰 `mark_passed()` 與 `hook.*.py`。 | P0 | [P00:DR-02], [P00:DR-04] |
| **FR-04** | Auto-Contract 2.0 動態契約測試 (`dev.testing.contract`) | 內建 `@contract_test` `AutoContractTestCase(WorkspaceTestFixture)`，對受測模組安裝於沙盒之 `@build` 產物驗證：installed `manifest.json` v2 合法與 `id` 對齊、`tasks.index.json` 與可選 `config.schema.json`/`contributes/_schema.json` 嚴格 JSON 校驗、`YscbClient.local` 載入與關閉 0 `ResourceWarning`、公開 CLI `--help` 無錯渲染。 | P0 | [P00:DR-03], [P00:DR-06] |
| **FR-05** | 二層沙盒模板配給器與滾動清理 (`dev.sandbox_provisioner`) | 以 100% 純 `ScopedVfs` 實作：每受測模組建立 1 份 `cache://dev/sandboxes/<run_id>/_template_<mod>/`（含 `project/`、`provider/`、`host/` 內 `yscb.py`、`yscb.config.json`、最小 `config/core/config.project.json`、`.yscb/.build/<mod>/<ver>.build.zip`、`.yscb/.modules/` 內 `core` + 遞迴 `dependencies` + 宿主已裝 `optional` + 解包之受測 `@build.zip`）；支援 Worker 沙盒複製、通過即刪、失敗保留滾動上限（預設 3 份）與 `--all` 全綠清空。 | P0 | [P00:DR-06], [P00:DR-07] |
| **FR-06** | 四階段兩段平行/串行 `dev test` 引擎與 CLI (`dev.tester`, `dev.testing.worker`, `module_entry.py`) | 掛載 `TestGroup` (`yscb dev test`, `SAFE`, `HYBRID`)；擴充 `DevConfig` 加入 `test: TestConfig` 與透明可覆寫 `check.rule_overrides` 預設值（精準豁免 `dev/testing/*.py` 之隔離/反射規則，零 `checker.py` 硬編碼）；四階段流程：自動 `dev build` + 模板建置 -> 隔離 Discovery 子行程（`--list` 提前回傳）-> Parallel Phase (`ThreadPoolExecutor` + `ctx.run_process`, `-X utf8 -B -W error::ResourceWarning`, `sys.unraisablehook`, JSON 結果檔) -> Serial Phase -> 完整日誌寫入 `cache://dev/test-logs/<target>_latest.log`、終端極簡摘要、零執行假綠守門與 `--perf` 0-skip 守門。 | P0 | [P00:DR-01], [P00:DR-06], [P00:DR-07] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 裸跑三層測試基類（繞過 `dev test` 直接 `python -m unittest`） | `setUp()` 檢查 `YSCB_DEV_TEST_WORKER_CONTEXT_FILE` 與有效憑證檔失敗，立即拋 `SandboxSecurityError`，絕不觸碰宿主工作區。 |
| **EC-02** | 純 `@logical_test` 宣告重型環境需求（`CLEAN_ROOM`/`NETWORK`/`VENV`） | `TestRequirementGate.evaluate()` 判定為架構衝突並直接 `FAIL`（非 `SKIP`），阻擋邏輯測試隱性膨脹。 |
| **EC-03** | 離線環境跑 `NETWORK`、無權限跑 `SYMLINK`、跨 OS 跑 `WINDOWS`/`POSIX`、未裝環境跑 `VENV` | `TestRequirementGate.evaluate()` 回傳 `SKIP` 並附明確原因，測試透過 `skipTest` 優雅跳過；於 `--perf` 軌道任何 `skipped > 0` 仍由守門判 `exit_code = 1`。 |
| **EC-04** | 無任何實際執行測項（全被 `-k` 或軌道過濾或目錄無測項） | 預設觸發反零執行假綠守門，回報明確錯誤並令 `exit_code = 1`；僅於顯式傳入 `--allow-empty` 或 `--list` 時允許 0 執行成功。 |
| **EC-05** | `--no-build` 時 `module.build://<mod>/` 無既有 `.build.zip` 或同時指定 `<name>` 與 `--all` | 立即回報結構化 `YscbError`（`CODEC_VALIDATION_FAILED` / `BUSINESS_FAILURE`）與明確修復提示，不建立殘留沙盒。 |
| **EC-06** | Worker 子行程逾時、崩潰、未產出結果 JSON 或出現 `ResourceWarning` / `sys.unraisablehook` 洩漏 | `ctx.run_process(..., timeout_sec=...)` 經 Core `ManagedProcessTree` 強制回收整棵行程樹；主進程記錄結構化失敗並保留該 Worker 沙盒供除錯；`sys.unraisablehook` 將未捕獲析構異常直接轉為該測項失敗。 |
| **EC-07** | 跨平台 Zip 解包惡意路徑穿越（Zip Slip）或 Windows 檔名限制 | `sandbox_provisioner.py` 解包 `.build.zip` 前以 `PurePosixPath` 嚴格校驗所有項目無 `..`、無前導 `/`、無磁碟機字元。 |
| **EC-08** | 步驟 1 零新測試檔約束與 `dev check` 向下相容 | 本計畫不新增或遷移 `dev`/`core` 實測檔；`CheckConfig.rule_overrides` 採可覆寫宣告預設（覆寫為 `{}` 即套用全嚴格規則），確保既有 `test_dev_check.py` 與 `test_dev_build_create.py` 全綠不退化。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 依賴純淨 (Tier 0) | `core_v2/source/dev/` 100% 僅使用 Python 3.11+ 標準庫與 `core.surface.sdk` / `core.surface.sdk.advanced`；零第三方套件、零內部 `core.*` 匯入、零 `Any`、零 `# type: ignore`、零裸 `assert`、零 `pickle`。 |
| **NFR-02** | 零特例與純 SDK 主行程 | 主行程調度模組（`tester.py`、`sandbox_provisioner.py`、`models.py`、`module_entry.py`）0 條 `dev check` 豁免；`checker.py` 0 模組名硬編碼；`dev/testing/*.py` 豁免集中宣告於 `DevConfig.check.rule_overrides`。 |
| **NFR-03** | 資源與跨平台安全 | 所有 Worker 強制 `-X utf8 -B -W error::ResourceWarning`；測試檔案層級條件複製沙盒（純 `LogicalTestFixture` 檔案零沙盒複製開銷）；完全支援 Windows 與 POSIX。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]` Gate 0 活規格 1:1 對齊**：`core_v2/tests/test_gate0.py` 對 `core.foundation.__all__`、常數值與函式簽名執行與 `core_v2/sub_module_design/foundation/foundation.md` 之 AST 1:1 校驗；新增 `PUBLIC_TEST_SANDBOX_ENV_KEY`、`is_test_sandbox_active` 與更新 `PUBLIC_ENV_ALLOWLIST` 時必須同步 `foundation.md` 與 `test_foundation_fs.py:395`。
- **`[!NOTE]` Draft 規格標記**：`test_gate0.py:2548` 要求 `core_v2/sub_module_design/dev/dev.md` 於 `sub_06` 正式轉正前維持包含 `"Draft"` 字樣。
- **`[!NOTE]` `ctx.vfs` 跨 scheme 讀取權限**：非 kernel 模組可讀 `module://`、`yscb.host://`、`module.source://`、`module.build://` 與讀寫自身 `cache://dev/...`，且 `try_get_physical_path()` 可合法解析實體 `HostPath` 供 `ctx.run_process` 傳參；唯獨 `yscb.py` 複製須經 `ctx.vfs.read_bytes("yscb.host://yscb.py")` 而非 `resolve_caller_uri`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[CLI / SDK] yscb dev test <mod|--all> [track/filter/exec flags]
     │
     ▼
[Host Process — 100% Pure SDK, 0 rule overrides]
  dev/tester.py
   ├─ Stage 1: dev/builder._build_single_module (unless --no-build)
   │           + dev/sandbox_provisioner.provision_module_template
   │             -> cache://dev/sandboxes/<run_id>/_template_<mod>/
   │                ├── project/  ├── provider/
   │                └── host/ (yscb.py, yscb.config.json, .yscb/.modules/{core,deps,<mod>@build}, .yscb/.build/<mod>/)
   ├─ Stage 2: ctx.run_process([python, -X utf8, -B, -W error::ResourceWarning, worker.py, --discover])
   │           -> JSON discovery plan (units with phase=parallel|serial, needs_workspace_sandbox)
   │           -> (--list returns immediately)
   ├─ Stage 3: Two-Phase Execution (YSCB_TEST_SANDBOX=1 [+ YSCB_OFFLINE=1 if not --network])
   │    ├─ Parallel Phase: ThreadPoolExecutor(max_workers=eff_jobs) -> ctx.run_process(worker.py --run-unit)
   │    │    (clone _template_<mod>/ ONLY if unit.needs_workspace_sandbox)
   │    └─ Serial Phase:   Sequential ctx.run_process(worker.py --run-unit) for Stress/Perf/Manual/@non_parallelizable/EXCLUSIVE_REQUIREMENTS
   └─ Stage 4: Aggregate JSON results -> write full log cache://dev/test-logs/<target>_latest.log
               -> cleanup passed sandboxes & rolling-prune failed runs (max 3; flush on --all green)
               -> anti-false-green & --perf 0-skip gate -> TestModuleOutput (HumanRenderable + ExitCodeProvider)

[Isolated Worker Subprocess — dev/testing/*.py]
  worker.py -> sys.path=[template/worker .modules/<mod>, .modules/core, dev_root]
            -> sys.unraisablehook trap + structured unittest.TestResult
            -> LogicalTestFixture / WorkspaceTestFixture / CleanRoomTestFixture / AutoContractTestCase
            -> write unit_result.json
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/foundation/primitives.py` | Modify | 新增 `PUBLIC_TEST_SANDBOX_ENV_KEY = "YSCB_TEST_SANDBOX"` 並加入 `PUBLIC_ENV_ALLOWLIST` |
| `core_v2/source/core/core/foundation/proc.py` | Modify | 新增 `is_test_sandbox_active(env=None)` 雙相容公開與私有沙盒鍵；同步 `read_flight_log_env()` |
| `core_v2/source/core/core/foundation/profiler.py` | Modify | 改引用 `PUBLIC_TEST_SANDBOX_ENV_KEY` 消除硬編碼重複字串 |
| `core_v2/source/core/core/foundation/__init__.py` | Modify | 匯出 `PUBLIC_TEST_SANDBOX_ENV_KEY` 與 `is_test_sandbox_active` |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | `_build_daemon_spawner` 改用 `is_test_sandbox_active()` |
| `core_v2/source/core/core/surface/cli/entrypoint.py` | Modify | `_maybe_emit_update_notice` 改用 `is_test_sandbox_active(env_map)` |
| `core_v2/source/core/core/packaging/installer/update_checker.py` | Modify | `check_if_due` 改用 `is_test_sandbox_active()` |
| `core_v2/sub_module_design/foundation/foundation.md` | Modify | 同步活規格公開常數、函式簽名與 `__all__` 以維持 Gate 0 1:1 對齊 |
| `core_v2/tests/test_foundation_fs.py` | Modify | 同步既有 `PUBLIC_ENV_ALLOWLIST` 集合斷言加入 `"YSCB_TEST_SANDBOX"` |
| `core_v2/source/dev/dev/testing/__init__.py` | New | `from dev.testing import ...` 統一公開門面與排序 `__all__` |
| `core_v2/source/dev/dev/testing/requirements.py` | New | 三軸正交宣告（`TestKind`、`TestRequirement`、`TestMetadata`、裝飾器、`@parametrize`、`resolve_test_metadata`、`TestRequirementGate`、`StressTestGuard`、`PerformanceAssert`） |
| `core_v2/source/dev/dev/testing/sandbox.py` | New | `SandboxSecurityError`、`WorkerContext` 強制守門、`SandboxEnv`、`CleanRoomEnv`、`CliRunResult`、隔離子行程輔助器 |
| `core_v2/source/dev/dev/testing/assertions.py` | New | 強型別斷言輔助（`assert_outcome_ok`/`error`、`assert_yscb_error`、`assert_cli_ok`/`fail`、`assert_dataclass_equal`） |
| `core_v2/source/dev/dev/testing/fixtures.py` | New | `LogicalTestFixture`、`WorkspaceTestFixture`、`CleanRoomTestFixture` 三層測試基類 |
| `core_v2/source/dev/dev/testing/contract.py` | New | `AutoContractTestCase` 動態契約驗證套件 |
| `core_v2/source/dev/dev/testing/worker.py` | New | 隔離 Discovery 與 Unit 執行 Worker 子行程入口（`-W error::ResourceWarning` + `sys.unraisablehook` + JSON 協定） |
| `core_v2/source/dev/dev/models.py` | Modify | 新增 `TestConfig`、`TestModuleInput`/`Output`、`TestCaseRecord`、`ModuleTestReport`；為 `CheckConfig.rule_overrides` 提供可覆寫之宣告預設 |
| `core_v2/source/dev/dev/sandbox_provisioner.py` | New | 純 `ScopedVfs` 閉包模板工作台配給、Worker 複製、失敗保留與滾動清理 |
| `core_v2/source/dev/dev/tester.py` | New | 四階段 `dev test` 兩段平行／串行調度引擎、日誌落檔與反零假綠守門 |
| `core_v2/source/dev/module_entry.py` | Modify | 掛載 `TestGroup` (`dev test`) 至 `DevModule` |
| `core_v2/source/dev/configurable/config.project.json.tmpl` | Modify | 補齊 `check.rule_overrides` 透明預設與 `test` 預設欄位 |
| `core_v2/sub_module_design/dev/dev.md` | Modify | 更新 Stage 3 測試框架設計定案狀態（維持 `Draft` 標記） |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01] `@parametrize` 延遲於 `LogicalTestFixture.__init_subclass__` 展開**：裝飾器僅掛載不可變規格元資料，於類別建立完成後才展開為 `test_<name>[<id>]` 方法並複製外層全部三軸屬性，徹底保證裝飾器疊加順序無關。
- **[P02:DR-02] `CheckConfig.rule_overrides` 採「宣告式可覆寫預設」對齊 `CoreConfig.vfs_access`**：`checker.py` 維持 0 模組名硬編碼；`CheckConfig.rule_overrides` 預設精準列出 `dev/testing/*.py` 所需之子行程隔離規則，使用者於 `config://dev` 明確設定即可完全覆寫（含覆寫為 `{}`）。
- **[P02:DR-03] Worker 上下文以檔案傳遞非 `_YSCB_*` 鍵 (`YSCB_DEV_TEST_WORKER_CONTEXT_FILE`)**：主進程透過 `ScopedVfs` 將不可變 JSON 上下文寫入 `cache://dev/sandboxes/<run_id>/`，並經 `ctx.run_process(env=...)` 傳遞檔案路徑與公開鍵 `YSCB_TEST_SANDBOX=1`；既不觸碰 `_YSCB_*` 私有保護線，又能對三層基類強制驗明正身。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# --- Core 2.0 Minimal Bridge (core.foundation) ---
PUBLIC_TEST_SANDBOX_ENV_KEY: Final[str] = "YSCB_TEST_SANDBOX"
def is_test_sandbox_active(env: Optional[Mapping[str, str]] = None) -> bool: ...

# --- dev.testing.requirements ---
class TestKind(Enum):
    LOGICAL = "Logical"
    CONTRACT = "Contract"
    E2E = "E2E"
    STRESS = "Stress"
    PERFORMANCE = "Performance"
    MANUAL = "Manual"

class TestRequirement(IntFlag):
    NONE = 0
    WORKSPACE = 1 << 0
    ISOLATED_SANDBOX = 1 << 1
    CLEAN_ROOM = 1 << 2
    SUBPROCESS = 1 << 3
    VENV = 1 << 4
    NETWORK = 1 << 5
    SYMLINK = 1 << 6
    WINDOWS = 1 << 7
    POSIX = 1 << 8

EXCLUSIVE_REQUIREMENTS: Final[TestRequirement] = TestRequirement.CLEAN_ROOM | TestRequirement.VENV
HEAVY_LOGICAL_CONFLICT_REQUIREMENTS: Final[TestRequirement] = (
    TestRequirement.CLEAN_ROOM | TestRequirement.NETWORK | TestRequirement.VENV
)

@dataclass(frozen=True, slots=True)
class TestMetadata:
    kind: TestKind
    explicit: bool
    requirements: TestRequirement
    non_parallelizable: bool
    non_parallelizable_reason: str
    timeout_ms: int
    explicit_reason: str = ""

def logical_test(target: _T) -> _T: ...
def contract_test(target: _T) -> _T: ...
def e2e_test(target: Optional[_T] = None, *, reason: Optional[str] = None) -> object: ...
def stress_test(target: Optional[_T] = None, *, timeout_ms: int = 60_000, reason: Optional[str] = None) -> object: ...
def perf_test(target: Optional[_T] = None, *, reason: Optional[str] = None) -> object: ...
def manual_test(target: Optional[_T] = None, *, reason: Optional[str] = None) -> object: ...
def requires(requirement: TestRequirement) -> Callable[[_T], _T]: ...
def non_parallelizable(target: Optional[_T] = None, *, reason: str = "") -> object: ...
def test_timeout(timeout_ms: int) -> Callable[[_T], _T]: ...
def parametrize(argnames: str | Sequence[str], argvalues: Sequence[object], *, ids: Optional[Sequence[str]] = None) -> Callable[[_F], _F]: ...
def resolve_test_metadata(cls: type[object], method_name: str, *, default_timeout_ms: int = 30_000) -> TestMetadata: ...

class TestRequirementGate:
    @staticmethod
    def evaluate(meta: TestMetadata, *, network_enabled: bool = False, probe_dir: Optional[Path] = None) -> tuple[str, str]: ...

class StressTestGuard:
    def run_concurrent(self, fn: Callable[[int, int], None], *, workers: int = 4, iterations: int = 10) -> None: ...

class PerformanceAssert:
    @staticmethod
    def measure_ms(fn: Callable[[], object], *, warmup: int = 1, iterations: int = 1) -> tuple[float, ...]: ...
    @staticmethod
    def assert_faster_than(elapsed_ms: float, budget_ms: float, label: str = "") -> None: ...
    @staticmethod
    def assert_p95_under(samples_ms: Sequence[float], budget_ms: float, label: str = "") -> float: ...

# --- dev.testing.sandbox & fixtures & contract ---
class SandboxSecurityError(RuntimeError): ...
class LogicalTestFixture(unittest.TestCase):
    default_timeout_ms: ClassVar[int] = 30_000
    temp_dir: Path
    def assert_outcome_ok(self, outcome: TaskOutcome[_T], msg: str = "") -> _T: ...
    def assert_outcome_error(self, outcome: TaskOutcome[object], expected_code: Optional[ErrorCode] = None, *, contains: Optional[str] = None, msg: str = "") -> ErrorDetail: ...
    def assert_yscb_error(self, fn: Callable[[], object], expected_code: Optional[ErrorCode] = None, *, contains: Optional[str] = None) -> YscbError: ...
    def assert_cli_ok(self, result: CliRunResult, *, stdout_contains: Optional[str] = None, msg: str = "") -> CliRunResult: ...
    def assert_cli_fail(self, result: CliRunResult, *, expected_exit: Optional[int] = None, stderr_contains: Optional[str] = None, msg: str = "") -> CliRunResult: ...
    def assert_dataclass_equal(self, actual: object, expected: object, *, ignore_fields: Sequence[str] = (), msg: str = "") -> None: ...

@requires(TestRequirement.WORKSPACE)
class WorkspaceTestFixture(LogicalTestFixture):
    sandbox: SandboxEnv
    def client(self, *extra_modules: Module | InMemoryModule) -> YscbClient: ...
    def run_cli(self, args: Sequence[str], *, timeout_sec: float = 60.0, env: Optional[Mapping[str, str]] = None, cwd: Optional[Path] = None) -> CliRunResult: ...
    def set_module_config(self, module_id: str, data: Mapping[str, JsonValue], *, local: bool = False) -> Path: ...
    def create_mock_source_module(self, module_id: str, *, version: str = "0.1.0.0", entry_source: Optional[str] = None, manifest_extra: Optional[Mapping[str, JsonValue]] = None) -> Path: ...
    def create_mock_package(self, module_id: str, *, version: str = "0.1.0.0", files: Optional[Mapping[str, str | bytes]] = None) -> Path: ...

@e2e_test(reason="Clean-room end-to-end deployment test")
@requires(TestRequirement.CLEAN_ROOM | TestRequirement.SUBPROCESS)
class CleanRoomTestFixture(LogicalTestFixture):
    clean_room: CleanRoomEnv
    def run_yscb(self, args: Sequence[str], *, cwd: Optional[Path] = None, timeout_sec: float = 120.0, env: Optional[Mapping[str, str]] = None) -> CliRunResult: ...

@contract_test
class AutoContractTestCase(WorkspaceTestFixture): ...

# --- dev.models / dev.tester / dev.sandbox_provisioner ---
@dataclass(frozen=True, slots=True)
class TestConfig:
    max_kept_sandboxes: int = 3
    default_timeout_sec: float = 300.0
    default_jobs: int = 0

@dataclass(frozen=True, slots=True)
class TestModuleInput:
    name: Annotated[Optional[str], Arg(summary="Target module ID under module.source://")] = None
    all: Annotated[bool, Option(short="a", summary="Test all modules under module.source://")] = False
    e2e: Annotated[bool, Option(summary="Include E2E track")] = False
    stress: Annotated[bool, Option(summary="Include Stress track (serial)")] = False
    perf: Annotated[bool, Option(summary="Include Performance track (serial, 0-skip enforced)")] = False
    manual: Annotated[bool, Option(summary="Include Manual track (serial, explicit opt-in)")] = False
    full: Annotated[bool, Option(summary="Run Logical+Contract+E2E+Stress tracks")] = False
    all_scopes: Annotated[bool, Option(summary="Run Logical+Contract+E2E+Stress+Performance tracks")] = False
    network: Annotated[bool, Option(summary="Allow network-requiring tests (do not set YSCB_OFFLINE=1)")] = False
    filter: Annotated[Optional[str], Option(short="k", summary="Substring filter on <file>::<Class>.<method>")] = None
    list_only: Annotated[bool, Option(long_name="list", summary="List matched tests and metadata without executing")] = False
    no_contract: Annotated[bool, Option(summary="Skip Auto-Contract 2.0 tests")] = False
    no_build: Annotated[bool, Option(summary="Reuse existing module.build://<mod>/*.build.zip without rebuilding")] = False
    no_check: Annotated[bool, Option(summary="Skip pre-build static check when building target module")] = False
    jobs: Annotated[int, Option(short="j", summary="Max parallel workers (0=auto, 1=serial)")] = 0
    sequential: Annotated[bool, Option(summary="Force sequential execution (equivalent to -j 1)")] = False
    timeout: Annotated[Optional[float], Option(summary="Per-worker hard timeout in seconds (0 disables)")] = None
    keep_sandbox: Annotated[bool, Option(summary="Retain sandboxes even when all tests pass")] = False
    max_failures: Annotated[int, Option(summary="Max failure tracebacks expanded in terminal summary")] = 10
    verbose: Annotated[bool, Option(short="v", summary="Print per-case execution timings")] = False
    allow_empty: Annotated[bool, Option(summary="Allow zero executed test cases without failing")] = False

@dataclass(frozen=True, slots=True)
class TestCaseRecord:
    node_id: str
    kind: str
    status: str
    duration_ms: float = 0.0
    phase: str = "parallel"
    requirements: tuple[str, ...] = ()
    message: str = ""
    traceback: str = ""

@dataclass(frozen=True, slots=True)
class ModuleTestReport:
    module_id: str
    ok: bool
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    listed: int = 0
    duration_ms: float = 0.0
    log_uri: str = ""
    kept_sandboxes: tuple[str, ...] = ()
    error: str = ""
    cases: tuple[TestCaseRecord, ...] = ()

@dataclass(frozen=True, slots=True)
class TestModuleOutput:
    reports: tuple[ModuleTestReport, ...]
    list_only: bool = False
    verbose: bool = False
    max_failures: int = 10
    @property
    def all_ok(self) -> bool: ...
    def exit_code(self) -> int: ...
    def render_text(self) -> str: ...

def run_tests(ctx: TaskContext, req: TestModuleInput) -> TestModuleOutput: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - 參數互斥錯誤（`<name>` 與 `--all` 並存或缺席、無效模組 ID、無效 `TestConfig` 數值）拋 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED / CONFIG_INVALID)`。
  - `--no-build` 缺既有 `.build.zip` 或無可測源碼模組拋 `YscbError(ErrorCode.BUSINESS_FAILURE)`。
  - 裸跑任何測試基類（欠缺合法 `WorkerContext`）拋 `SandboxSecurityError`。
  - 測項失敗、超時、Worker 崩潰、零執行未設 `--allow-empty` 或 `--perf` 有 `skipped > 0` 統一透過 `TestModuleOutput.exit_code() == 1` 回傳非零退出碼，不中斷其餘模組或日誌落檔。
- **階段決策紀錄**：`[P03:DR-01]` `TestModuleInput` 延續 `BuildModuleInput`/`CheckModuleInput` 之 `all: Annotated[bool, Option(short="a", ...)]`，並對 `--list` 採用 Core SDK 原生之 `list_only: Annotated[bool, Option(long_name="list", ...)] = False`，避免遮蔽內建 `list` 型別同時保留直覺 CLI 介面。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 完整覆蓋 `[P00:DR-01]` ~ `[P00:DR-07]`。
- [x] **邊界防護**：EC-01 ~ EC-08 均具明確防線與結構化錯誤碼。
- [x] **依賴純淨**：滿足 Tier 0 純標準庫與純 SDK 邊界 (`NFR-01` ~ `NFR-03`)。
- **靈魂拷問與防護解法**：
  1. *若受測模組為 `dev` 本身或 `core` 本身，`sys.path` 順序會不會誤測到宿主舊版而非剛打包的 `@build`？* -> 解法：Worker 啟動時優先將沙盒 `.yscb/.modules/<target>` 與 `.yscb/.modules/core` 置於 `sys.path` 最前端，宿主的 `dev_root` 僅在目標非 `dev` 時作為 `dev.testing` 載入來源，確保 `dev test dev` 與 `dev test core` 100% 測試最新 `@build` 產物。
  2. *`dev test <mod>` 在 `LogicalTestFixture` 檔案是否會多餘複製沙盒？* -> 解法：Discovery 階段標記每個執行單元的 `needs_workspace_sandbox`（僅當該單元含 `WorkspaceTestFixture` 或 Auto-Contract 時為 `True`），純 `Logical` 檔直接以唯讀 `sys.path` 參考 `_template_<mod>/host/.yscb/.modules/` 與輕量 `temp_dir`，達成零工作台拷貝開銷。
  3. *`test_gate0.py` 與 `test_dev_check.py` / `test_dev_build_create.py` 會不會因 `foundation.md` 或 `DevConfig` 變動而失敗？* -> 解法：同步 `foundation.md` 1:1 契約、同步 `test_foundation_fs.py:395`、`CheckConfig.rule_overrides` 提供可覆寫宣告預設並於本階段結束前實測回歸驗證。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格** | `core_v2/sub_module_design/foundation/foundation.md` | Modify | 同步 `PUBLIC_TEST_SANDBOX_ENV_KEY`、`PUBLIC_ENV_ALLOWLIST` 與 `is_test_sandbox_active` |
| **活規格** | `core_v2/sub_module_design/dev/dev.md` | Modify | 同步 Stage 3 (`dev test 2.0` + `dev.testing` 三軸架構) 落地狀態（維持 `Draft` 標記） |
| **1.x 知識庫** | `docs/**` | N/A | 依主計畫邊界約束，1.x 主線文檔完全不異動 |
| **微觀註解** | 新增與異動源碼檔案 Docstrings | Modify | 維持繁體中文精準契約 Docstrings |
| **發布日誌** | `CHANGELOG.md` | N/A | 留待 Phase 07 結案時依決策更新 |

- **決策定稿**：**[P04:DR-01]** 確認本子計畫嚴守步驟 1 邊界（零新實測檔），先以 Pre-Code 盲審核驗規格，再依 Core -> `dev.testing` -> `dev` 引擎順序推進，並實測 `gate0`、`test_dev_build_create`、`test_dev_check` 與 `dev build dev` / `dev check dev`。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 Core 2.0 最小公開橋接（`PUBLIC_TEST_SANDBOX_ENV_KEY`、`is_test_sandbox_active`、4 處呼叫點整合、`foundation.md` 與 `test_foundation_fs.py` 同步）
- [x] **TASK-02**：實作 `dev.testing` 工具包（`requirements.py`、`sandbox.py`、`assertions.py`、`fixtures.py`、`contract.py`、`worker.py`、`__init__.py`）
- [x] **TASK-03**：實作主行程 `dev test` 引擎與組態／CLI（`models.py`、`sandbox_provisioner.py`、`tester.py`、`module_entry.py`、`config.project.json.tmpl`）
- [x] **TASK-04**：驗證 `gate0`、`test_dev_build_create`、`test_dev_check`、以及 `dev check dev` / `dev build dev` / `dev test --list` 契約可編譯性與合規性
- [x] **TASK-DOC**：更新 `core_v2/sub_module_design/dev/dev.md`（Stage 3 落地摘要）與所有新增檔案之精準 Docstrings

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | 端對端冒煙驗證發現 `sandbox_provisioner.copy_vfs_tree` 略過空目錄（導致 `w0_dev/project/` 與 `provider/` 未於複製時建立）；已原地補上空目錄建立並重驗通過。 | 已原地修復並通過實機冒煙與回歸驗證 |
