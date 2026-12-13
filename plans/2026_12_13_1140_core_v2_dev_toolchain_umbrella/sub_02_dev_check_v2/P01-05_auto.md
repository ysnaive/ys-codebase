# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 Dev 靜態憲法檢查引擎 (`dev check 2.0`)  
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
| **FR-01** | `dev check` CLI 與強型別 DTO | 於 `DevModule` 新增 `CheckGroup`，提供 `dev check [name] [--all] [--static-only] [--strict]`；回傳凍結強型別 `CheckModuleOutput`（實作 `render_text()` 與 `exit_code()`），`name` 與 `--all` 互斥。 | P0 | [P00:DR-01], [P00:DR-03] |
| **FR-02** | `DevConfig` 宣告式規則組態 | `DevModule.config_type = DevConfig`（含 `check.rule_overrides` 與 `check.rule_severities`），透過 `ctx.load_config(DevConfig)` 載入 `config://dev`，`configurable/config.project.json.tmpl` 預設皆為空 `{}`；不寫死豁免任何模組 ID，非法模組 ID、未知規則 ID、非法嚴重度（非 `FAIL`/`WARN`/`OFF`）或非法路徑樣式立即拋 `ErrorCode.CONFIG_INVALID`。 | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-03** | A 類 Manifest 與結構檢核 | 驗證 `manifest.json`（UTF-8 JSON、`schema_version == 2`、12 鍵閉集、`id == 目錄名`、非保留 ID、`SemVer4`、合法存在之 `entry` 相對路徑、合法 `dependencies`/`optional`/`pip_dependencies`/`venv_group`/`eager_warmup`/`onboarding`/`release`）；攔截 1.x `scripts/hook.*.py` 與源碼內殘留編譯產物（`tasks.index.json`/`config.schema.json`/`contributes/_schema.json`）。 | P0 | [P00:DR-03] |
| **FR-04** | B 類統一跨模組匯入邊界 | 單一通用公式：允許 stdlib、自身內部套件（相對匯入或模組內實際存在之頂層 `.py`/子包）、宣告於 `dependencies`/`optional` 之 `yscb.<dep>.sdk`（含其子模組）、`core.surface.sdk(.advanced)`（對自身 `id != 'core'` 者為唯一合法 `core` 公開門面）；封殺未宣告/非 `.sdk` 之 `yscb.*`、跨源碼模組內部匯入、Tier 0 未宣告第三方匯入與 `pickle`。 | P0 | [P00:DR-01], [P00:DR-03] |
| **FR-05** | C 類語法型別反模式與 D 類隔離規則 | 實作完整 C 類（`SYNTAX_ERROR` 含 0 `SyntaxWarning`、`SYMTABLE_UNDEFINED`、`SYMTABLE_UNUSED_LOCAL`、`UNUSED_OR_DUPLICATE_IMPORT`、`DUPLICATE_DEF`、`MUTABLE_DEFAULT_ARG`、`FORBIDDEN_ANY`、`FORBIDDEN_TYPE_IGNORE`、`FORBIDDEN_ASSERT`、`FORBIDDEN_PRINT`、`FORBIDDEN_PROCESS_CACHE`、`FORBIDDEN_DYNAMIC_REFLECTION`）與 D 類（`FORBIDDEN_IMPLICIT_CWD`、`FORBIDDEN_SYS_PATH_MUTATION`、`FORBIDDEN_OS_ENVIRON`、`FORBIDDEN_RAW_OPEN`、`FORBIDDEN_OS_PATH`、`FORBIDDEN_HOST_PATHLIB`、`FORBIDDEN_SUBPROCESS`、`FORBIDDEN_THREADING_LOCK`），全部預設 `FAIL`；`tests/**` 僅檢 `SYNTAX_ERROR`。 | P0 | [P00:DR-03], [P00:DR-04] |
| **FR-06** | E 類契約可編譯性驗證 | 預設（非 `--static-only`）於靜態 A~D 檢核後呼叫 `core.compile_contracts` 驗證最新源碼契約可編譯，失敗記為 `CONTRACT_COMPILE_FAILED`；`--static-only` 略過子行程編譯。 | P0 | [P00:DR-03] |
| **FR-07** | `dev build` 前置預檢連動 | `BuildModuleInput` 新增 `no_check: bool = False`；`dev build` 預設於呼叫 `core.compile_contracts` 與寫入 `.build/` 前自動預跑靜態 `dev check --static-only`，失敗即中止建置並保留既有 `.build/<mod>/`，`--no-check` 可顯式略過。 | P0 | [P00:DR-05] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `dev check` 同時提供 `name` 與 `--all`，或兩者皆未提供 | 拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED)` 附修正指令提示。 |
| **EC-02** | 目標模組目錄不存在或 `name` 非合法 `ModuleId` | 非法 ID 拋 `CODEC_VALIDATION_FAILED`；目錄不存在拋 `BUSINESS_FAILURE`。 |
| **EC-03** | `config://dev` 含未知 `rule_id`、非法 `severity`、無效 `module_id` 或含 `..`/`\` 之 glob 樣式 | 檢核啟動前立即拋 `YscbError(ErrorCode.CONFIG_INVALID)`，拒絕靜默吞錯或誤放行。 |
| **EC-04** | `manifest.json` 損毀或非 JSON | 記錄 `MANIFEST_INVALID` 並安全跳過依賴/契約編譯步驟（不崩潰），仍繼續掃描其餘檔案或 `--all` 其他模組。 |
| **EC-05** | `source/<mod>/tests/**` 含 `assert`、`pathlib.Path`、`open()` 等測試常用碼 | 豁免 B/C/D 隔離與反模式規則，僅執行 `ast.parse` 與 `SyntaxWarning` 檢查；語法錯誤仍報 `SYNTAX_ERROR`。 |
| **EC-06** | 專案透過 `rule_overrides` 為某模組特定檔案豁免某規則，或透過 `rule_severities` 將規則降級為 `WARN`/`OFF` | 命中檔案 glob 之該規則不報錯；降為 `WARN` 時預設 exit 0、`--strict` 下 exit 1；降為 `OFF` 則略過該規則。 |
| **EC-07** | `dev build` 預檢失敗（含 `--all` 部分模組預檢失敗） | 不呼叫 `core.compile_contracts`、不清理或寫入 `.build/<mod>/`；單模組拋 `BUSINESS_FAILURE`，`--all` 記錄該模組 `ok=False` 並回傳 exit 1。 |
| **EC-08** | 模組內以 `from .sub import ...`、純路徑 `PurePosixPath`、或 `@overload` 撰寫合規程式碼 | 正確識別為合規，零誤報；`dev check dev` 與 `dev create` 新骨架 100% 零豁免 `PASS`。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 依賴純淨與零特例 | `core_v2/source/dev/` 100% 僅匯入 `core.surface.sdk`、`core.surface.sdk.advanced` 與 Python 3.11+ 標準庫；檢查引擎內零模組 ID 硬編碼豁免；`dev check dev` 須 0 FAIL / 0 WARN 自檢通過。 |
| **NFR-02** | 雙模式潔淨與零污染 | 全程經 `ScopedVfs` 唯讀掃描源碼（零 `source/` 寫入）；於 `-B` 與 `-O -B` 雙模式搭配 `-W error::ResourceWarning` 皆 100% 通過且 0 `SyntaxWarning`。 |
| **NFR-03** | 單一規則識別碼真理 | 所有規則 ID 集中定義於單一凍結常數 `KNOWN_RULE_IDS`，供規則引擎、`DevConfig` 校驗與輸出報表共用。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]` Core 2.0 SDK 分層邊界**：`ModuleId`、`SemVer4`、`VersionConstraint`、`JsonValue` 位於 `core.surface.sdk.advanced`；`ErrorCode`、`YscbError`、`TaskContext`、`Module`、`TaskGroup`、`Arg`、`Option`、`TaskRef`、`task` 位於 `core.surface.sdk`。
- **`[!NOTE]` `DataclassCodec` 凍結映射與 `SchemaExporter`**：`Module.config_type` 必須為 `@dataclass(frozen=True, slots=True)` 且遞迴無 `Any`；`ctx.load_config(DevConfig)` 解碼回傳之 `Mapping` 為 `MappingProxyType`。
- **`[!NOTE]` `dev` 自檢不自咬原則**：`dev/checker.py` 自身檢查 `FORBIDDEN_TYPE_IGNORE` 應掃描 `tokenize.COMMENT` 而非原始字串搜尋，檢查 `FORBIDDEN_ANY` / `FORBIDDEN_DYNAMIC_REFLECTION` 應查 AST 節點（`ast.Name`/`ast.Attribute`）而非字串常數，確保 `dev check dev` 零豁免通過。
- **`[!NOTE]` Gate 0 測試註冊約束**：`core_v2/tests/` 下任何新增 `.py` 檔案須同步註冊至 `test_gate0.py::all_suite_mods`（更新計數），且不得含 `Any`、`# type: ignore`、裸 `print()` 或白盒私屬性存取。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
CLI / SDK: dev check [name | --all] [--static-only] [--strict]
  -> CheckGroup.check(req, ctx)
       1. ctx.load_config(DevConfig) -> validate_check_config(cfg.check) [fail-fast CONFIG_INVALID]
       2. discovery.discover_source_modules(ctx) -> target module IDs + sibling source module set
       3. check_single_module(ctx, mod_id, ...):
            [A] Manifest v2 (12-key closed schema, SemVer4, entry) & Structure (hook.*, stale contracts)
            [B~D] ScopedVfs single-pass walk (.py):
                  - tests/** -> ast.parse + SyntaxWarning only
                  - business .py -> tokenize (type:ignore) + ast.parse + symtable + single AST visitor
                  - apply rule_overrides (module_id -> rule_id -> posix globs) & rule_severities
            [E] if not static_only and manifest valid -> ctx.call(core.compile_contracts)
       4. -> CheckModuleOutput (render_text / exit_code)

CLI / SDK: dev build [name | --all] [--no-clean] [--no-check]
  -> BuildGroup.build(req, ctx)
       if not req.no_check:
           check_single_module(..., static_only=True) -> fail => abort before compile/write
       -> ctx.call(core.compile_contracts) -> deterministic .build.zip
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/dev/dev/discovery.py` | New | 抽離 `discover_source_modules`、`parse_ignore_patterns` 與 `match_posix_glob` 供 `builder.py` 與 `checker.py` 共用（DRY）。 |
| `core_v2/source/dev/dev/models.py` | Modify | 新增 `CheckConfig`、`DevConfig`、`CheckSeverity`、`CheckIssue`、`ModuleCheckReport`、`CheckModuleInput`/`Output`、`BuildModuleInput.no_check`。 |
| `core_v2/source/dev/dev/ast_rules.py` | New | 純無 I/O 之 AST / symtable / tokenize 規則引擎（B/C/D 類規則實作，自 `checker.py` 拆出維持高內聚）。 |
| `core_v2/source/dev/dev/checker.py` | New | 實作 `KNOWN_RULE_IDS`、`validate_check_config`、Manifest v2 驗證器、A~E 五大維度調度與 `check_modules` / `check_single_module`。 |
| `core_v2/source/dev/dev/builder.py` | Modify | 改用 `discovery.py` 共用函式，整合預設前置 `check_single_module(..., static_only=True)` 與 `--no-check` 略過。 |
| `core_v2/source/dev/module_entry.py` | Modify | 新增 `CheckGroup`（`dev check`），於 `DevModule` 註冊 `config_type = DevConfig` 並掛載 `CheckGroup`。 |
| `core_v2/source/dev/configurable/config.project.json.tmpl` | Modify | 補上 `check.rule_overrides` 與 `check.rule_severities` 空預設骨架。 |
| `core_v2/tests/test_dev_check.py` | New | 針對性測試：A~E 各類規則正反案例、`config://dev` 覆寫/降級/非法校驗、`tests/` 豁免、`dev build` 預檢與 `--no-check`、`dev check dev` 與 `dev create` 自檢。 |
| `core_v2/tests/test_dev_build_create.py` | Modify | 補齊 `core` 測試 fixture 之合法 `entry`（`core/__init__.py`）以配合 `dev build` 預設預檢。 |
| `core_v2/tests/test_gate0.py` | Modify | 註冊 `tests.test_dev_check` 至 `all_suite_mods`（計數 12 -> 13）。 |
| `core_v2/sub_module_design/dev/dev.md` | Modify | 更新 Stage 2 狀態、純 SDK 匯入邊界修正與統一無特例 `dev check 2.0` 規格。 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01] `discovery.py` 共用抽取**：將原屬 `builder.py` 的模組探索與 POSIX glob 比對邏輯抽離為 `dev/discovery.py`，確保 `builder.py` 與 `checker.py` 共用單一規則實作。
- **[P02:DR-02] 零模組名硬編碼之 `core.*` 門面判定**：`FORBIDDEN_CORE_IMPORT` 以通用關係判定——任何模組匯入其他模組 `M` 時僅能走 `M` 的公開 SDK；對 `core` 而言公開 SDK 為 `core.surface.sdk(.advanced)`，故僅當 `mod_id != "core"` 匯入非門面 `core.*` 時違規，而非豁免特定使用者模組。
- **[P02:DR-03] 結構化 `manifest.json` 驗證不依賴 Core 私有模組**：`dev` 為純 SDK 模組，不匯入 `core.metadata.config`，直接利用 `core.surface.sdk.advanced` 之 `ModuleId`、`SemVer4`、`VersionConstraint` 與標準庫 `re` 實作等價 12 鍵閉集與 PEP 503/440 靜態驗證。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core_v2/source/dev/dev/discovery.py
def discover_source_modules(ctx: TaskContext) -> tuple[str, ...]: ...
def parse_ignore_patterns(raw_text: str) -> tuple[str, ...]: ...
def is_excluded_rel_path(rel_posix: str, patterns: Sequence[str]) -> bool: ...
def match_posix_glob(rel_posix: str, pattern: str) -> bool: ...

# core_v2/source/dev/dev/models.py
class CheckSeverity(Enum):
    FAIL = "FAIL"
    WARN = "WARN"
    OFF = "OFF"

@dataclass(frozen=True, slots=True)
class CheckConfig:
    rule_overrides: Mapping[str, Mapping[str, tuple[str, ...]]] = field(default_factory=dict)
    rule_severities: Mapping[str, str] = field(default_factory=dict)

@dataclass(frozen=True, slots=True)
class DevConfig:
    check: CheckConfig = field(default_factory=CheckConfig)

@dataclass(frozen=True, slots=True)
class CheckModuleInput:
    name: Annotated[Optional[str], Arg(summary="Target module ID under module.source://")] = None
    all: Annotated[bool, Option(short="a", summary="Check all modules under module.source://")] = False
    static_only: Annotated[bool, Option(summary="Skip core.compile_contracts subprocess check")] = False
    strict: Annotated[bool, Option(summary="Treat WARN issues as FAIL (non-zero exit code)")] = False

@dataclass(frozen=True, slots=True)
class CheckIssue:
    rule_id: str
    category: str
    severity: str
    message: str
    file_path: str = ""
    line: int = 0

@dataclass(frozen=True, slots=True)
class ModuleCheckReport:
    module_id: str
    ok: bool
    files_scanned: int = 0
    contract_checked: bool = False
    fail_count: int = 0
    warn_count: int = 0
    issues: tuple[CheckIssue, ...] = ()

@dataclass(frozen=True, slots=True)
class CheckModuleOutput:
    reports: tuple[ModuleCheckReport, ...]
    strict: bool = False
    @property
    def all_ok(self) -> bool: ...
    def exit_code(self) -> int: ...
    def render_text(self) -> str: ...

# BuildModuleInput 擴充
@dataclass(frozen=True, slots=True)
class BuildModuleInput:
    name: Annotated[Optional[str], Arg(summary="Target module ID under module.source://")] = None
    all: Annotated[bool, Option(short="a", summary="Build all modules under module.source://")] = False
    no_clean: Annotated[bool, Option(summary="Keep previous files in module.build://<mod>/")] = False
    no_check: Annotated[bool, Option(summary="Skip pre-build static compliance check")] = False

# core_v2/source/dev/dev/checker.py
KNOWN_RULE_IDS: Final[frozenset[str]]
def validate_check_config(cfg: CheckConfig) -> tuple[Mapping[str, Mapping[str, tuple[str, ...]]], Mapping[str, str]]: ...
def check_single_module(
    ctx: TaskContext,
    mod_id: str,
    *,
    static_only: bool = False,
    strict: bool = False,
    sibling_modules: frozenset[str] = frozenset(),
    check_config: Optional[CheckConfig] = None,
) -> ModuleCheckReport: ...
def check_modules(ctx: TaskContext, req: CheckModuleInput) -> CheckModuleOutput: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - `name` 與 `--all` 互斥違反或非法 `ModuleId` $\to$ `YscbError(ErrorCode.CODEC_VALIDATION_FAILED)`。
  - `config://dev` 含非法模組 ID、未知規則 ID、非法嚴重度（非 `FAIL`/`WARN`/`OFF`）或含 `..`/`\` 之 glob 樣式 $\to$ `YscbError(ErrorCode.CONFIG_INVALID)`。
  - 單一指定模組目錄不存在、`--all` 無模組、或 `dev build` 單模組前置預檢失敗 $\to$ `YscbError(ErrorCode.BUSINESS_FAILURE)`。
  - 單模組 `dev check` 檢出違規時**不拋例外**，改回傳 `CheckModuleOutput`（`ok=False`, `exit_code() == 1`），以保留完整結構化診斷明細供人類與 `--json` 消費。
- **階段決策紀錄**：`[P03:DR-01]` `CheckIssue.severity` 採用 `str`（`"FAIL"` / `"WARN"`）以維持 JSON 輸出簡潔直覺，並以 `CheckSeverity` Enum 封閉校驗合法值。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-07 皆已於介面簽名與檔案盤點完整對齊。
- [x] **邊界防護**：EC-01 ~ EC-08 皆具備明確錯誤碼、靜態降級或測試覆蓋規劃。
- [x] **依賴純淨**：100% 符合 NFR-01 ~ NFR-03（純 SDK 門面、零模組名特判、零源碼污染）。
- **靈魂拷問與防護解法**：
  1. **`dev` 自身是否會被自己的 AST 規則誤殺？**：`FORBIDDEN_TYPE_IGNORE` 只掃 `tokenize.COMMENT`（不掃字串字面值）；`FORBIDDEN_ANY` / `FORBIDDEN_DYNAMIC_REFLECTION` 只檢 AST `Name`/`Attribute`/`Call` 節點；`FORBIDDEN_HOST_PATHLIB` 精準放行 `PurePath`/`PurePosixPath`/`PureWindowsPath`（`builder.py`/`discovery.py` 使用 `PurePosixPath`）。
  2. **`SchemaExporter` 與 `DataclassCodec` 能否無錯處理 `DevConfig` 巢狀 `Mapping` 與預設值？**：實作階段將直接以 `core.compile_contracts` 編譯 `dev` 驗證 `config.schema.json` 產出與 `ctx.load_config(DevConfig)` 雙向解碼；若遇 `SchemaExporter` 限制（例如 `default_factory=dict`），改用 `MappingProxyType({})` 或調整型別並回寫偏差表。
  3. **`UNUSED_OR_DUPLICATE_IMPORT` 在 `from __future__ import annotations` 下會不會誤殺僅用於型別註記的符號？**：收集字串型別註記與所有 `ast.Name` 載入節點（包含函式參數/回傳/變數註記），避免誤報型別專用匯入；`if TYPE_CHECKING:` 區塊一併計入。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **子模組設計規格** | `core_v2/sub_module_design/dev/dev.md` | Modify | 更新 Stage 2 實作現況、修正純 SDK 匯入邊界說明、紀錄統一無特例 `dev check 2.0` 與 `DevConfig` 規則覆寫契約 |
| **專案知識庫 (`docs/`)** | `docs/**` | N/A | 1.x 主線文檔零異動（Core 2.0 設計文檔集中於 `core_v2/sub_module_design/`） |
| **微觀註解** | `core_v2/source/dev/**/*.py` | Modify | 補齊 `discovery.py`、`checker.py`、`models.py`、`builder.py`、`module_entry.py` 中文精簡模組與函式 Docstrings |
| **發布日誌** | `CHANGELOG.md` | Modify | 於 Phase 7 結案時追加 `sub_02` 變更摘要 |

- **決策定稿**：**[P04:DR-01]** `core_v2/source/core/` 維持零改動原則；所有規則、組態契約與測試全數收斂於 `core_v2/source/dev/`、`core_v2/tests/` 與 `core_v2/sub_module_design/dev/dev.md`。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：建立 `core_v2/source/dev/dev/discovery.py` 抽離共用模組掃描與 POSIX glob 比對；更新 `dev/models.py` 定義 `DevConfig`/`CheckConfig`/`CheckModuleInput`/`CheckModuleOutput` 與 `BuildModuleInput.no_check`。
- [x] **TASK-02**：實作 `core_v2/source/dev/dev/ast_rules.py` 與 `core_v2/source/dev/dev/checker.py`（`KNOWN_RULE_IDS`、`validate_check_config`、Manifest v2 驗證器、A~E 五大維度靜態檢查與契約編譯整合）。
- [x] **TASK-03**：更新 `core_v2/source/dev/dev/builder.py`（整合 `discovery.py` 與預設前置 `dev check --static-only` + `--no-check`）、`module_entry.py`（掛載 `CheckGroup` 與 `config_type = DevConfig`）及 `configurable/config.project.json.tmpl`。
- [x] **TASK-04**：撰寫 `core_v2/tests/test_dev_check.py` 並註冊於 `test_gate0.py`，更新 `test_dev_build_create.py` 中 `core` fixture `entry`，執行 `-B` 與 `-O -B` 雙模式測試驗證（含 `dev check dev` 與 `dev create` 自檢）。
- [x] **TASK-DOC**：同步更新 `core_v2/sub_module_design/dev/dev.md` 與相關源碼微觀 Docstrings。

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | 將純無 I/O 之 Python AST/symtable/tokenize 規則自 `dev/checker.py` 拆分為內部輔助模組 `dev/ast_rules.py`，維持單檔高內聚與可讀性；`checker.py` 對外公開 API 簽名 100% 不變。 | 已同步更新 §2.2 檔案清單並納入 `dev check dev` 自檢驗證。 |
