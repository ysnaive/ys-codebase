# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 統一能力橋接與 Dev 2.0 骨架 / `dev create` / `dev build` (`sub_01_core_bridge_and_dev_build_create`)  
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
| **FR-01** | 組態驅動統一 `AccessPolicy` | 新增共用函式 `resolve_vfs_access_policy(config_view)` 讀取 `config://core` 之 `vfs_access.{extra_writable_schemes, readonly_tunnel_modules}`；缺席時提供 `dev` 開箱預設值，存在時完全覆寫（可移除 `dev` 或授予任意自訂模組）；直接呼叫 `AccessPolicy(...)` 執行白名單守門並將 `ValueError` 轉拋 `CONFIG_INVALID`（零跨套件私有符號匯入）；取代 `factory.py` 與 `services.py` 兩處硬編碼；同步更新 `configurable/config.project.json.tmpl`。 | P0 | `[P00:DR-01]` |
| **FR-02** | 修復 `factory.py` `_schema.json` 格式 Bug | 修正 `factory.py` `_TIER1_COMPILE_INDEX_SNIPPET` 與 Tier 0 fallback probe，改以 `compile_extension_points(...).to_json()` 輸出完整 `ContributesSchemaBundle` JSON（含 `target_module`/`schema_version`/`points_schema`），可 100% 通過 `ContributesSchemaBundle.from_json()` 載入。 | P0 | `[P00:DR-02]` |
| **FR-03** | Core 公開 `SDK_ONLY` 契約編譯任務 `core.compile_contracts` | 於 `SystemKernelPort` 與 `WorkspaceKernel`（含 `_LazyCliKernelSession` 委派）新增 `compile_module_source_contracts(...)`，並於 `CoreSystemModule` 註冊唯讀 `SDK_ONLY`（省略 `cli` 參數）／`SAFE`／`PARALLEL` 系統任務 `core.compile_contracts`：驗證源碼目錄 `manifest.json` 並回傳 `tasks_index`、`config_schema`、`contributes_schema`、`version`、`tier` 與 `compiled_with`。`core` 模組直接編譯 `CoreSystemModule`；一般模組採隔離子行程兩段式編譯（優先當前 Core Python，若遇 `ImportError`/`ModuleNotFoundError` 且屬 Tier 1 則回退既有 `.venv` Python，絕不隱式 `pip install`）。 | P0 | `[P00:DR-02]`, `[P00:DR-03]` |
| **FR-04** | `dev 2.0` 純 SDK 模組骨架與 `dev create` | 建立 `core_v2/source/dev/`（`manifest.json` v2、版號 `2.0.0.0`、Tier 0、僅匯入 `core.surface.sdk` 與 `core.surface.sdk.advanced`）；實作 `dev create <name> [--desc "..."]`（`CONDITIONAL`），透過 `ctx.vfs` 於 `module.source://<name>/` 生成符合 2.0 規範之骨架（`manifest.json` `0.1.0.0`、`module_entry.py`、`configurable/config.project.json.tmpl`、`.yscbignore`、`tests/__init__.py`）。 | P0 | `[P00:DR-01]`, `[P00:DR-05]` |
| **FR-05** | `dev build` 確定性打包與零源碼污染 | 實作 `dev build [name] [--all] [--no-clean]`（`CONDITIONAL`）：透過 `ctx.call` 調用 `core.compile_contracts` 編譯三份靜態契約並直接注入 `module.build://<mod>/<ver>.build.zip`（嚴禁寫回 `module.source://<mod>/`）；採固定時間戳 `(2020,1,1,0,0,0)`、排序路徑與 `ZipInfo.create_system = 3`（閉環 `TODO-31`）；保留 `tests/` 與 `configurable/`，以純標準庫 `fnmatch`/`PurePosixPath` 依 `.yscbignore` 與預設快取規則排除雜訊；組裝成功後才清空舊 `.build/<mod>/` 並原子寫入（`--no-clean` 時不清空）。 | P0 | `[P00:DR-03]`, `[P00:DR-04]`, `[P00:DR-05]` |
| **FR-06** | 專屬輕量驗證與活規格同步 | 撰寫 `core_v2/tests/test_dev_build_create.py`（並於 `test_gate0.py` 登記納管 AST 審計）覆蓋 FR-01~FR-05 與 `dev build dev` $\to$ `core.install dev@build` 實機自舉；同步更新對應 Active Living Specs 與 `dev.md`，通過 `gate0`（`-B` / `-O -B`）且零 `ResourceWarning` / `SyntaxWarning`。 | P0 | `[P00:DR-05]` |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `config://core` `vfs_access` 嘗試授予核心私有/隔離協議（如 `module`、`yscb.venv`、`storage.local`）或型別錯誤 | `resolve_vfs_access_policy` 捕獲 `AccessPolicy` 校驗之 `ValueError` 並轉拋 `YscbError(ErrorCode.CONFIG_INVALID)`，絕不靜默放行。 |
| **EC-02** | `config://core` 顯式設 `vfs_access.extra_writable_schemes: {}` 或授予其他模組 `custom_tool` | 完全覆寫預設值：`dev` 失去寫權，`custom_tool` 獲得同等寫權。 |
| **EC-03** | Tier 1 模組頂層 `import` 第三方套件且本機尚未建置對應 `.venv` | `core.compile_contracts` 不執行 `pip install`，回傳明確 `YscbError(ErrorCode.ENV_BUILD_FAILED, ..., remediation=...)`。 |
| **EC-04** | `dev create` 傳入非法模組 ID、保留字 `core` 或目標 `module.source://<name>` 已存在 | 拒絕覆寫並拋出 `ErrorCode.CODEC_VALIDATION_FAILED`（非法名稱）或 `ErrorCode.BUSINESS_FAILURE`（保留字／已存在），源碼目錄零殘留。 |
| **EC-05** | `dev build` 未指定模組名且未帶 `--all`，或兩者同時指定，或目標模組不存在 / `manifest.json` 損毀 | 立即回傳 `ErrorCode.CODEC_VALIDATION_FAILED`（參數組合錯誤）、`ErrorCode.BUSINESS_FAILURE`（模組不存在）或 `ErrorCode.CONFIG_INVALID`（清單損毀），既有 `.build/<mod>/` 舊檔不被提前誤刪。 |
| **EC-06** | `dev build --all` 遭遇部分模組失敗 | 單一模組失敗記錄錯誤於結果清單，其餘模組仍完成建置，輸出 `ExitCodeProvider` 非零退出碼（`1`）。 |
| **EC-07** | 目標模組包含符號連結或目錄穿越路徑 | 經 `ScopedVfs` 掃描與讀寫時依 `Honest-but-Buggy` 基線拒絕符號連結與路徑逃逸。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 依賴與門面純淨 | `core_v2/source/dev/` 100% Python 3.11+ 標準庫、0 第三方依賴、0 `Any`、0 內部 `core.*` 或 `core.foundation.*` 匯入（僅用 `core.surface.sdk` 與 `core.surface.sdk.advanced`）；`core.surface.sdk` (53) 與 `sdk.advanced` (38) 門面零膨脹。 |
| **NFR-02** | 跨平台確定性 | 同一源碼樹連續建置兩次產出完全一致的 `.build.zip` SHA-256，所有 `ZipInfo.create_system == 3`。 |
| **NFR-03** | 憲法與靜態守門 | `gate0` 與 `test_dev_build_create.py` 於 `-B` 與 `-O -B` 雙模式皆通過、`0 ResourceWarning`、`0 SyntaxWarning`。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]` Gate 0 嚴格規則**：`core_v2/tests/test_gate0.py` 禁 `Any`、禁動態反射、禁未使用頂層匯入或私有符號，並要求所有新增公開符號與對應 Living Spec 1:1 對齊（包含 `__all__`）。
- **`[!NOTE]` `ScopedVfs` 能力邊界**：`dev` 模組不得繞過 `ctx.vfs` 直接使用裸 `open()` 操作 `module.source://` / `module.build://`；`io.BytesIO` 記憶體組裝 Zip 後經 `ctx.vfs.write_bytes` 原子落檔即可零裸 I/O。
- **`[!NOTE]` `core.compile_contracts` 子行程跨模組 SDK 註冊**：編譯源碼模組時若其宣告 `dependencies`/`optional` 引用同倉其他模組之 `yscb.<dep>.sdk`，須將已安裝與 `source/` 內既有模組一併建立 `ModuleSdkCatalogEntry` 傳入子行程。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[config://core/config.project.json (vfs_access)]
        │
        ▼ resolve_vfs_access_policy(config_view)   (Domain 5 execution.runtime.services)
  AccessPolicy(extra_writable_schemes, readonly_tunnel_modules)
        │  (預設含 dev；可完整覆寫/移除/授予任何自訂模組)
        ▼
  VfsHub / ScopedVfs (factory.py + services.py 零 dev 硬編碼)

[CLI: yscb dev build <mod>] ──> DevModule (純 core.surface.sdk)
        │
        ├── 1. ctx.call("core.compile_contracts", {module_id, source_uri})
        │        └─> CoreSystemModule (Domain 6 surface.bootstrap)
        │              ├─ 校驗 manifest.json (parse_manifest_dict)
        │              ├─ core 模組 -> compile_tasks_index(CoreSystemModule) + builtin contracts
        │              └─ 一般模組 -> 隔離子行程 (Core Python -> 遇 ImportError 且 Tier 1 回退 .venv Python)
        │                   └─ 回傳 tasks_index + config_schema + contributes_schema (.to_json())
        ├── 2. ctx.vfs 走訪 module.source://<mod>/ (套用 .yscbignore + 預設快取排除，保留 tests/ 與 configurable/)
        ├── 3. 記憶體組裝確定性 Zip (排序路徑 + 固定時間戳 + create_system=3 + 注入三份編譯 JSON，不寫回 source/)
        └── 4. 清除舊 module.build://<mod>/ (除非 --no-clean) 並原子寫入 module.build://<mod>/<ver>.build.zip
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/execution/runtime/module_slot.py` | Modify | `ProtectedModuleLoader.__init__` 新增選配 `modules_root: Optional[HostPath] = None`（預設維持 `.modules/` 邊界）供源碼編譯子行程免拷貝載入 |
| `core_v2/source/core/core/execution/runtime/services.py` | Modify | 新增 `resolve_vfs_access_policy(config_view)` 取代硬編碼 `dev_mid` |
| `core_v2/source/core/core/execution/runtime/__init__.py` | Modify | 匯出 `resolve_vfs_access_policy` |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | 改用 `resolve_vfs_access_policy`；修復 L252/L2104 `_schema.json` 改用 `.to_json()`；於 `WorkspaceKernel` 與 `_LazyCliKernelSession` 實作 `compile_module_source_contracts(...)` |
| `core_v2/source/core/core/surface/bootstrap/system_module.py` | Modify | 於 `SystemKernelPort` 宣告 `compile_module_source_contracts(...)`；新增 `CompileContractsInput`、`CompileContractsOutput` 與 `SDK_ONLY` 任務 `core.compile_contracts` |
| `core_v2/source/core/core/surface/bootstrap/__init__.py` | Modify | 匯出 `CompileContractsInput`、`CompileContractsOutput` |
| `core_v2/source/core/configurable/config.project.json.tmpl` | Modify | 補充預設 `vfs_access` 區段文件化範本 |
| `core_v2/sub_module_design/execution/runtime.md` | Modify | 同步 `resolve_vfs_access_policy` 公開簽名（Gate 0 1:1 對齊） |
| `core_v2/sub_module_design/surface/composition_and_bootstrap.md` | Modify | 同步 `SystemKernelPort`、`WorkspaceKernel`、`core.compile_contracts`、`CompileContracts*` 與 `vfs_access` 規格 |
| `core_v2/sub_module_design/dev/dev.md` | Modify | 更新 Stage 1 已定案項目與 `sub_01` 進度備註 |
| `core_v2/source/dev/manifest.json` | Create | `dev 2.0` Tier 0 模組清單（`schema_version: 2`, `version: "2.0.0.0"`） |
| `core_v2/source/dev/configurable/config.project.json.tmpl` | Create | `dev` 最小預設組態模板 |
| `core_v2/source/dev/.yscbignore` | Create | `dev` 打包排除規則 |
| `core_v2/source/dev/module_entry.py` | Create | `DevModule(Module)` 宣告式入口（`ScaffoldGroup`、`BuildGroup`） |
| `core_v2/source/dev/dev/__init__.py` | Create | `dev` 內部套件入口 |
| `core_v2/source/dev/dev/models.py` | Create | `Create*`、`Build*` 與 `CompileContracts*` 不可變強型別 DTO / `TaskRef`（使用 `sdk.advanced.JsonValue`） |
| `core_v2/source/dev/dev/scaffold.py` | Create | `dev create` 骨架生成邏輯（純 `ScopedVfs`） |
| `core_v2/source/dev/dev/builder.py` | Create | `dev build` 確定性打包引擎（純 `ScopedVfs` + `zipfile` + `fnmatch` + `core.compile_contracts`） |
| `core_v2/tests/test_dev_build_create.py` | Create | 本階段專屬輕量驗證測試檔（含 `dev@build` 實機安裝自舉） |
| `core_v2/tests/test_gate0.py` | Modify | 登記 `tests.test_dev_build_create` 至 `audit_self_test_ast`（`all_suite_mods` 同步納管） |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01] `resolve_vfs_access_policy` 置於 `execution.runtime.services`**：遵守六域單向 DAG（Domain 5 可匯入 Domain 2 `AccessPolicy` 且已定義 `ConfigViewPort`），讓 `services.py` 與 Domain 6 `factory.py` 單點共用、零循環依賴。
- **[P02:DR-02] `dev` 不擴充 `core.surface.sdk` 符號數**：維持主門面 53 + 進階門面 38 零膨脹；`dev` 透過標準 `TaskRef("core.compile_contracts", ...)` 呼叫 Core 公開 `SDK_ONLY` 系統任務。
- **[P02:DR-03] 源碼編譯支援工作區 `source/` + `.modules/` 合併 SDK 目錄**：使尚未安裝至 `.modules/` 之同倉依賴模組於 `dev build` 子行程載入時亦能正確解析 `yscb.<dep>.sdk`。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core/execution/runtime/services.py (re-exported in core.execution.runtime)
def resolve_vfs_access_policy(config_view: ConfigViewPort) -> AccessPolicy: ...

# core/surface/bootstrap/system_module.py (re-exported in core.surface.bootstrap)
@dataclass(frozen=True, slots=True)
class CompileContractsInput:
    module_id: str
    source_uri: str = ""

@dataclass(frozen=True, slots=True)
class CompileContractsOutput:
    module_id: str
    version: str
    tier: int
    tasks_index: JsonObject
    config_schema: Optional[JsonObject] = None
    contributes_schema: Optional[JsonObject] = None
    compiled_with: str = "core_subprocess"

# SystemKernelPort (system_module.py) & WorkspaceKernel (factory.py)
def compile_module_source_contracts(self, module_id: ModuleId, source_dir: HostPath) -> CompileContractsOutput: ...

# CoreSystemModule @task(name="core.compile_contracts", security=SecurityTier.SAFE,
#                        concurrency=ConcurrencyMode.PARALLEL)  # 省略 cli 即自動為 TaskExposure.SDK_ONLY
def compile_contracts(self, ctx: TaskContext, req: CompileContractsInput) -> CompileContractsOutput: ...

# core_v2/source/dev/dev/models.py (純 core.surface.sdk + core.surface.sdk.advanced.JsonValue)
@dataclass(frozen=True, slots=True)
class CreateModuleInput:
    name: Annotated[str, Arg(summary="New module ID (e.g. my_tool)")]
    desc: Annotated[str, Option(summary="Module description")] = ""

@dataclass(frozen=True, slots=True)
class BuildModuleInput:
    name: Annotated[Optional[str], Arg(summary="Target module ID under module.source://")] = None
    all: Annotated[bool, Option(short="a", summary="Build all modules under module.source://")] = False
    no_clean: Annotated[bool, Option(summary="Keep previous build artifacts in module.build://<mod>/")] = False
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - `resolve_vfs_access_policy`：無效 `vfs_access` 結構或非 `AccessPolicy` 允許授權之協議一律轉拋 `YscbError(ErrorCode.CONFIG_INVALID)`。
  - `core.compile_contracts`：缺失源碼目錄拋 `ErrorCode.BUSINESS_FAILURE`；`manifest.json` 違規拋 `ErrorCode.CONFIG_INVALID`；Tier 1 缺第三方相依且無 `.venv` 拋 `ErrorCode.ENV_BUILD_FAILED`（附明確 `remediation`）；編譯子行程例外拋 `ErrorCode.BUSINESS_FAILURE`。
  - `dev create` / `dev build`：參數違規拋 `ErrorCode.CODEC_VALIDATION_FAILED`；保留字／已存在／缺模組拋 `ErrorCode.BUSINESS_FAILURE`。
- **階段決策紀錄**：`[P03:DR-01]` `CompileContractsOutput.tasks_index` / `config_schema` / `contributes_schema` 採嚴格 `JsonObject`（`dev` 側對應 `Mapping[str, JsonValue]`），確保跨進程 `DataclassCodec` 編解碼零失真且不新增任何 SDK 匯出符號。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 100% 映射 `[P00:DR-01]` ~ `[P00:DR-05]` 並對齊介面簽名。
- [x] **邊界防護**：EC-01 ~ EC-07 皆具備明確錯誤碼與防破壞保護（建置失敗前絕不清空舊 `.build/<mod>/`）。
- [x] **依賴純淨**：滿足 NFR-01 ~ NFR-03；`dev` 0 內部域匯入、0 裸 `open()`。
- **靈魂拷問與防護解法**：
  1. **Q：若專案組態覆寫 `vfs_access` 時拼錯協議名，啟動建核如何處置？**
     - 解：`resolve_vfs_access_policy` 於 `WorkspaceKernel.__init__` 早期依 `Honest-but-Buggy` Fail-Closed 拋出帶明確欄位名與合法協議清單之 `CONFIG_INVALID` 並阻斷建核（避免在權限受損下啟動），開發者依錯誤指引直接編輯 `config/core/config.project.json`（或 `.config.local/core/config.local.json`）修正即可恢復。
  2. **Q：`dev build core` 時 `core` 的 `manifest.json` 指向 `core/__init__.py` 而非 `module_entry.py`，子行程會不會炸？**
     - 解：`core.compile_contracts` 對 `module_id == "core"` 走內建 `CoreSystemModule` + `core_builtin_extension_points()` 直編路徑，同時仍嚴格校驗 `source/core/manifest.json`。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **內核活規格** | `core_v2/sub_module_design/execution/runtime.md` | Modify | 登記 `resolve_vfs_access_policy` 1:1 公開簽名 |
| **內核活規格** | `core_v2/sub_module_design/surface/composition_and_bootstrap.md` | Modify | 登記 `core.compile_contracts`、`CompileContracts*` 與 `vfs_access` |
| **模組草案規格** | `core_v2/sub_module_design/dev/dev.md` | Modify | 更新 Stage 1 已落地項目與統一能力邊界 |
| **微觀註解** | 新增與修改之 `.py` Docstrings | Modify | 精準記載輸入/輸出、信任邊界與不變量 |
| **發布日誌** | `CHANGELOG.md` | Modify | 於 Phase 7 結案時追加本子計畫摘要 |

- **決策定稿**：**[P04:DR-01]** `sub_01` 全量採純標準庫 + `ScopedVfs` 實作，於 Pre-Code 盲審通過後立即分步落地並以 `test_dev_build_create.py` + `gate0` 雙模驗證。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `resolve_vfs_access_policy` 並於 `services.py`、`factory.py` 與 `config.project.json.tmpl` 移除硬編碼 `dev` 特例（FR-01）
- [x] **TASK-02**：修復 `factory.py` `_schema.json` 輸出格式 Bug（`.to_json()`）並實作 `compile_module_source_contracts` 與 `core.compile_contracts` 公開 `SDK_ONLY` 系統任務（FR-02、FR-03）
- [x] **TASK-03**：建立 `core_v2/source/dev/` 純 SDK 模組骨架，實作 `dev create` 與 `dev build`（FR-04、FR-05）
- [x] **TASK-04**：撰寫 `core_v2/tests/test_dev_build_create.py` 並執行 `-B`/`-O -B` 實機驗證與 `gate0` 守門（FR-06）
- [x] **TASK-DOC**：同步更新 `runtime.md`、`composition_and_bootstrap.md`、`dev.md` 與源碼 Docstrings

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| `TASK-02` | `Minor` | `ProtectedModuleLoader` 原先強制限定 `workspace_root/.modules/` 邊界，為讓 `core.compile_contracts` 隔離子行程免磁碟拷貝直接載入 `source/<mod>`，新增向後相容之選配參數 `modules_root: Optional[HostPath] = None`（預設 `None` 維持嚴格 `.modules/` 邊界） | 已同步更新 `core_v2/sub_module_design/execution/runtime.md` 並通過 `gate0` 1:1 校驗 |
