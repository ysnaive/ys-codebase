# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core/Dev 2.0 UX 與本地路徑語意打磨 (`2026_12_19_1612_core_dev_v2_ux_and_path_polish`)  
> 建立日期：2026-12-19  
> 所屬主計畫：None  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `config.local/` 與 `storage.local/` 去 `.` 前綴乾淨切換與母倉雙列防洩密 | 全 `core_v2/`（Core 18 支源碼、3 份活規格、6 支測試、Dev 2 檔、`yscb.py`）將實體目錄由 `.config.local`／`.storage.local` 全面切換為 `config.local`／`storage.local`（零舊路徑相容讀取；語意協議 `config.local://`／`storage.local://` 與 `yscb.config.local.json` 檔名維持不變）；同步將 `"config.local"`、`"storage.local"` 納入 `INS_RESERVED_NON_MODULE_IDS`（`models.py:49`）、`CFG_RESERVED_NON_MODULE_IDS`（`manifest.py:30`）、`_BOOT_RESERVED_NON_MODULE_IDS`（`yscb.py:83`）及所有控制面保護清單、共置 `reserved_dirs`、`core/gitignore` 與 `0o700`/DACL 權限；前置更新母倉 `ys_codebase/config/core/contribute.json` 保留 1.x 舊規則並雙列新增 `config.local/`、`storage.local/` 後執行 `yscb.py gitignore sync` 同步根 `.gitignore` 防 Git 與 Google Drive `cloud` 外洩（嚴禁異動 1.x `ys_codebase/source/**`）。 | P0 | [P00:DR-01] |
| **FR-02** | Python 3.11 啟動相容性修復與靜態守門 (`R01 H-01`) | 修復 `core_v2/yscb.py:836` PEP 701 f-string 表達式內反斜線語法（抽取區域變數），並於 `core_v2/verify_repo_meta.py` 新增針對 Python 3.11 f-string 反斜線限制之靜態詞法守門，涵蓋 `core_v2/yscb.py`、`core_v2/source/core/` 與 `core_v2/source/dev/`。 | P0 | [P00:DR-04] |
| **FR-03** | `[Launcher Update]` 假陽性修復、`yscb self-update` 同源推導與 `dev release` `.sha256` 補齊 (`R01 H-03`) | `entrypoint.py` `_maybe_emit_update_notice` 與 `core_v2/yscb.py` `_handle_self_update`（未顯式給 `--url` 時）統一優先依工作區有效 provider（`local.default_provider` -> `installed.core.provider` -> `base.default_provider`）推導 `<provider>/yscb.py` 來源，僅於未配置或無效時回退預設 URL；`core_v2/source/dev/dev/releaser.py` 於 `sync_launcher=True` 時同步輸出 `module.release://yscb.py.sha256`（`<sha256>  yscb.py\n`），徹底消除空白目錄同源假陽性警告與 `self-update` 誤降級回 1.x 風險。 | P0 | [P00:DR-02] |
| **FR-04** | CLI `-h / --help` 群組摘要與對標 1.x 排版打磨 | `ModuleTasksIndex`（維持 `TASKS_INDEX_SCHEMA_VERSION = 2` 向下相容）新增選填 `group_summaries: Mapping[str, str]`（JSON 鍵 `"group_summaries"`）；`Module`／`TaskGroup` 新增不可變 `group_summaries`（`MappingProxyType({})`）與選填 `summary` 宣告並貫通 `_CompiledModuleSurfaceRegistry`、`compile_tasks_index` 與 `factory.py` 3 處索引重建；`parser.py` 優先以 `group_summaries` 填入中間節點摘要取代 `Command group '<seg>'`；`CoreSystemModule` 與 `DevModule` 補齊全數群組摘要；`HelpRenderer` 依 1.x 打磨風格強化人類模式排版（根層分列 `CORE COMMANDS:` 與 `MODULE COMMANDS:`、清晰區塊分隔與操作提示，同時保留 `AGENT`/`NON_TTY` 精簡模式與既有契約）。 | P0 | [P00:DR-02], [P00:DR-03] |
| **FR-05** | 啟動器與 CLI 雙端延遲匯入加速 | `core_v2/yscb.py` 將僅用於冷自舉／修復／自更新的標準庫模組（`ast`、`urllib.*`、`http.client`、`zipfile`、`zlib`、`shutil`、`subprocess`、`uuid`、`hashlib`、`ctypes`、`msvcrt`/`fcntl`，含將 `_SafeRedirectHandler` 移入工廠函式）改為函式內按需延遲匯入；`entrypoint.py` 將僅用於 `_maybe_emit_update_notice` 的 `core.packaging.installer` 與僅用於人類呈現的 `core.surface.sdk.advanced` 改為按需延遲匯入，並於 `test_core_architecture.py` `_assert_no_local_imports` 建立精確最小白名單。 | P1 | [P00:DR-05] |
| **FR-06** | Core 內建指令人類輸出美化、`.yscb_schemas_probed` 遷移與 `dev` 收邊 | 維持 `SystemResultView` 公開簽名與 `--json` 輸出 `{"summary", "data", "code"}` 100% 不變下，於 `SystemResultView.render_text()` 為高頻內建指令（`list`、`status`、`DeploymentReport` 類、`daemon status/start/stop/reload`、`file-lock *`、`uri *`、`config list/get/set/unset/reload`、`env *`、`fs *`、`gitignore *`、`contributes list/check`）實作精簡人類摘要／表格呈現（`inspect` 類保留結構化顯示）；將 `factory.py` `.modules/<mod>/.yscb_schemas_probed` 遷至 `.cache/core/schema_probes.json` 原子維護（零寫入 `.modules/<mod>/`）；修復 `dev/releaser.py:493` 複用 `has_control_chars` 並補齊 `dev/manifest.json` 敘述。 | P1 | [P00:DR-06] |
| **FR-07** | Wave 1 治理 SSOT 刷新與測試殘留清理 | 刷新 `core_v2/ROADMAP.md` 與 `core_v2/handoff.md` 對齊 14 協議、Wave 1 完封、`dev.md` Active Living Spec 與最新 LOC／已結案 TODO；將 `core_v2/source/core/tests/` 4 處殘留 `COALESCE` 註解／訊息正名為 `SERIALIZE`。 | P2 | [P00:DR-07] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 工作區共置（`yscb_root == proj_root`）或母倉同步時出現 `config.local/`、`storage.local/` | `core/gitignore`、共置 `reserved_dirs`、`rules.py` 控制面保護與母倉 `contribute.json`/`.gitignore` 全部攔截，零入版控、零進 Google Drive `cloud`、零跨模組越界讀寫 |
| **EC-02** | 本地離線 provider 未附帶 `yscb.py` 或 `yscb.py.sha256`，或工作區尚未初始化即執行 `yscb self-update` | `UpdateChecker` 讀不到伴隨 `yscb.py` 時回傳 `yscb_host_drift=False`（零誤報）；未初始化工作區 `self-update` 安全回退 `DEFAULT_SELF_UPDATE_URL`；顯式 `--url` 永遠覆寫推導值 |
| **EC-03** | 舊版磁碟 `tasks.index.json`（無 `"group_summaries"` 鍵）或無 `group_summaries` 宣告之模組 | `ModuleTasksIndex.from_json_dict` 預設空映射 `MappingProxyType({})`，`parser.py` 優雅回退 `Command group '<seg>'`，100% 向下相容 schema v2 |
| **EC-04** | `.cache/core/schema_probes.json` 損毀、非合法 JSON 或為 Symlink | `factory.py` fail-open 忽略該快取並正常重探測，寫入前拒斥 Symlink 並採 `atomic_write_json` 原子替換，絕不污染 `.modules/<mod>/` |
| **EC-05** | `entrypoint.py` 或 `yscb.py` 延遲匯入後執行 `verify_repo_meta.py` 與 `test_core_architecture.py` 靜態／執行期型別檢查 | `typing.get_type_hints` 零 `NameError`、`yscb.py` 零非標準庫匯入、`_assert_no_local_imports` 僅對明確白名單函式放行且 DAG/export 規則 100% 照常檢核 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 架構與相容守門 | 嚴守 6 域 DAG、Python 3.11+ 語法相容、`core.surface.sdk` 公開門面與 `SystemResultView` `--json` 結構零破壞、19 份 Active Living Specs 100% 1:1 對齊 |
| **NFR-02** | 品質與潔淨室 | 零 `ResourceWarning`／`SyntaxWarning`、`verify_repo_meta.py` / `dev check dev` / `dev test dev` / `dev test core` 全綠；1.x `ys_codebase/source/**`、`docs/**`、根 `yscb.py`、`AGENTS.md`、`.agents/**` 零異動 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]` `SystemResultView` 契約鎖定**：`composition_and_bootstrap.md`、`entrypoint.py:1196-1208` 與 `_cli_e2e_suite.py:8589` 均綁定 `SystemResultView(summary, data, code)`，人類輸出美化必須收斂在 `render_text()` 內且不改動 `--json` 欄位鍵。
- **`[!NOTE]` `_cli_e2e_suite.py:3048-3055` 舊測試語意**：該測試原藉 `self-update` 忽略本地 `default_provider` 回退 HTTPS 來測 `YSCB_OFFLINE=1 -> transport_lost`，修復 `H-03` 後須改以顯式遠端 `--url` 驗證離線拒斥並新增同源推導正向測試。
- **`[!NOTE]` 不可變類屬性紅線**：`Module.group_summaries`／`TaskGroup.group_summaries` 預設值須採 `MappingProxyType({})`（禁可變 `dict` 類屬性），避免違反 `verify_repo_meta.py` 不可變全域／類屬性守門。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[FR-01] Mother repo contribute.json + .gitignore (dual-list) -> core_v2/{vfs,space,config,contributes,installer,runtime,bootstrap,cli,sdk,yscb.py,dev/testing} -> config.local/ & storage.local/
[FR-02] core_v2/yscb.py:836 (extract base var) + core_v2/verify_repo_meta.py (Python 3.11 f-string backslash AST/token gate)
[FR-03] dev/releaser.py (write yscb.py + yscb.py.sha256) -> entrypoint.py & yscb.py (derive <effective_provider>/yscb.py) -> UpdateChecker / self-update
[FR-04] Module/TaskGroup.group_summaries -> _CompiledModuleSurfaceRegistry -> compile_tasks_index (tasks.index.json v2) -> parser.py CliCommandNode -> HelpRenderer (1.x-aligned human / compact agent)
[FR-05] yscb.py (defer cold stdlib + _SafeRedirectHandler factory) + entrypoint.py (defer packaging.installer & sdk.advanced + narrow architecture test allowlist)
[FR-06] SystemResultView.render_text() (structured human formatter, unchanged JSON) + factory.py (.cache/core/schema_probes.json) + dev/{releaser.py,manifest.json}
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `ys_codebase/config/core/contribute.json`、`.gitignore` | Modify | 前置保留 1.x `.config.local`/`.storage.local` 並雙列新增 `config.local/`、`storage.local/`，再由 `yscb.py gitignore sync` 同步根 `.gitignore` 防 Git 與 Google Drive `cloud` 外洩 |
| `core_v2/source/core/core/filesystem/{vfs/mount,vfs/scoped,space/gitignore,space/registry,space/rules}.py` | Modify | `config.local`／`storage.local` 實體掛載、保留控制目錄與內建排除規則切換 |
| `core_v2/source/core/core/metadata/{config/__init__,config/matrix,config/snapshot,config/manifest,contributes/aggregator,contributes/surface_helpers,contributes/workspace_builtins}.py` | Modify | `config.local`／`storage.local` 切換；`manifest.py` 對齊 `CFG_RESERVED_NON_MODULE_IDS` 與擴充 `register_compiled_module_surface_meta` / `lookup_compiled_module_group_summaries`；`config/__init__.py` 公開匯出 `lookup_compiled_module_group_summaries` |
| `core_v2/source/core/core/packaging/installer/{models,deployer,engine}.py` | Modify | `models.py` 將 `"config.local"`、`"storage.local"` 納入 `INS_RESERVED_NON_MODULE_IDS`；`deployer`/`engine` 清理、交易守衛與遷移回滾路徑切至 `config.local`／`storage.local` |
| `core_v2/source/core/core/execution/runtime/services.py` | Modify | 空間 DB 與模組組態掃描路徑切換至 `config.local`／`storage.local` |
| `core_v2/source/core/core/surface/sdk/{declarative,client}.py` | Modify | `Module`/`TaskGroup` 新增 `group_summaries`（`MappingProxyType({})`）與選填 `summary`；`client.py` 切換 `config.local`／`storage.local` |
| `core_v2/source/core/core/surface/cli/{index,parser,help_renderer,entrypoint}.py` | Modify | `ModuleTasksIndex.group_summaries`、`parser.py` 群組摘要查找、`HelpRenderer` 1.x 風格排版對標、`entrypoint.py` 同源 `self_update_url` 推導＋`installer`/`sdk.advanced` 延遲匯入＋`config.local` 切換 |
| `core_v2/source/core/core/surface/bootstrap/{factory,system_module}.py` | Modify | `factory.py` 3 處 `ModuleTasksIndex` 透傳 `group_summaries`、`.yscb_schemas_probed` 遷至 `.cache/core/schema_probes.json`、`config.local`/`storage.local` 切換；`system_module.py` 補齊 `CoreSystemModule.group_summaries` 與 `SystemResultView.render_text()` 人類摘要格式化 |
| `core_v2/yscb.py` | Modify | 修復 L836 Python 3.11 f-string、切換 `config.local`、`_handle_self_update` 依有效 provider 推導 `yscb.py`、冷自舉 stdlib 全面延遲匯入 |
| `core_v2/source/dev/{manifest.json,module_entry.py,dev/releaser.py,dev/testing/fixtures.py}` | Modify | `manifest.json` 補敘述、`DevModule.group_summaries`、`releaser.py` 寫出 `yscb.py.sha256` 與複用 `has_control_chars`、`fixtures.py` 切換 `config.local` |
| `core_v2/verify_repo_meta.py`、`core_v2/sub_module_design/{filesystem/vfs,metadata/config,surface/cli,surface/sdk,surface/composition_and_bootstrap}.md`、`core_v2/{ROADMAP,handoff}.md` | Modify | 新增 Python 3.11 f-string 靜態守門；1:1 同步受影響活規格；刷新 `ROADMAP.md`／`handoff.md` |
| `core_v2/source/core/tests/{_boot,_harness,_cli_e2e_suite,_runtime_daemon_suite,test_core_architecture,test_metadata_packaging,test_vfs_storage_space,test_surface_sdk}.py`、`core_v2/source/dev/tests/test_release.py` | Modify | 對齊 `config.local`/`storage.local`、`_assert_no_local_imports` 最小白名單、更新 `H-03` 測試與新增 FR-01~FR-06 回歸測試、清理 4 處 `COALESCE` 註解殘留 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `ModuleTasksIndex.group_summaries: Mapping[str, str] = field(default_factory=dict)`（於 `__post_init__` 凍結為 `MappingProxyType(dict(...))`，JSON 選填物件鍵 `"group_summaries"`）保持 `TASKS_INDEX_SCHEMA_VERSION = 2` 零破壞向下相容且對齊 `verify_repo_meta.py` 預設值工廠 AST 校驗；鍵為模組內相對指令路徑（如 `"file-lock"`、`"config"`），`TaskGroup` 若宣告單一群組 `summary` 則自動收錄，`Module.group_summaries` 優先覆寫並支援多群組 `TaskGroup`。
- **[P02:DR-02]** `SystemResultView` 維持既有公開簽名 `(summary, data, code)` 與 `--json` 輸出不變，於 `render_text()` 依結構特徵分派精簡人類可讀格式化（列表表格、狀態欄位、部署異動摘要、`file-lock`／`uri`／`env`／`fs` 清單），`config/schema/contributes inspect` 保留結構化 JSON 便於查閱。
- **[P02:DR-03]** `.yscb_schemas_probed` 單檔遷為 `.cache/core/schema_probes.json`（格式 `{"schema_version": 1, "modules": {"<mod_id>": "<version>"}}`），統一經 `atomic_write_json` 寫入並對 Symlink／損毀 fail-open，確保 `.modules/<mod>/` 嚴格唯讀潔淨。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core/metadata/config/manifest.py (re-exported in core/metadata/config/__init__.py)
def register_compiled_module_surface_meta(
    yscb_module: object,
    *,
    aliases: tuple[str, ...] = (),
    description: str = "",
    root_default_tasks: frozenset[TaskId] = frozenset(),
    group_summaries: Mapping[str, str] = MappingProxyType({}),
) -> None: ...
def lookup_compiled_module_group_summaries(yscb_module: object) -> Mapping[str, str]: ...

# core/surface/sdk/declarative.py
class TaskGroup(Generic[TModule_co]):
    summary: ClassVar[str] = ""
    group_summaries: ClassVar[Mapping[str, str]] = MappingProxyType({})

class Module:
    group_summaries: ClassVar[Mapping[str, str]] = MappingProxyType({})

# core/surface/cli/index.py
@dataclass(frozen=True, slots=True)
class ModuleTasksIndex:
    module_id: ModuleId
    module_aliases: tuple[str, ...] = ()
    description: str = ""
    tasks: tuple[IndexedTaskEntry, ...] = ()
    schema_version: int = TASKS_INDEX_SCHEMA_VERSION
    group_summaries: Mapping[str, str] = field(default_factory=dict)
```

- **錯誤與例外契約 (Error & Exception Contracts)**：非法 `group_summaries`（非字串鍵值）於編譯與 `from_json_dict` 拋 `YscbError(CONFIG_INVALID)`（對齊 `index.py:828-829, 1051-1055`）；`schema_probes.json` 讀取異常或 Symlink fail-open 重探測；`self-update` 推導遠端 URL 時若處於離線模式仍拋 `transport_lost`，SHA-256 校驗失敗拋 `package_integrity_error`。
- **階段決策紀錄**：`[P03:DR-01]` `ModuleTasksIndex.group_summaries` 以 `MappingProxyType(dict(...))` 凍結於 `__post_init__`，確保 `ModuleTasksIndex` 維持深度不可變並相容 `verify_repo_meta.py` 不可變物件守門。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-07 完整涵蓋 `[P00:DR-01]` ~ `[P00:DR-07]`。
- [x] **邊界防護**：EC-01 ~ EC-05 覆蓋共置保護、離線/無伴隨 `yscb.py`、舊索引相容、探測快取 fail-open 與延遲匯入型別檢核。
- [x] **依賴純淨**：嚴守 6 域 DAG、Python 3.11+、53+38 SDK 鎖定與零 1.x 源碼異動。
- **靈魂拷問與防護解法**：
  1. *`HelpRenderer` 調整 1.x 排版會不會破壞既有 E2E 測試對 `Usage:`、`SUBCOMMANDS:` 或 `compact_mode` 的斷言？* -> 實作前盤點全部 `HelpRenderer` 測試斷言，維持關鍵區塊標題與 `AGENT`/`NON_TTY` 精簡模式相容，根層分列 `CORE COMMANDS:` / `MODULE COMMANDS:` 並補齊全數群組摘要。
  2. *雙端延遲匯入後，若子函式內部異常型別需要捕捉 `HTTPError`/`BadZipFile`，會不會因未匯入而拋 `NameError`？* -> 在 `yscb.py` 僅於實際會觸發 HTTP/Zip 的函式內先匯入或透過小型輔助函數統一轉換例外，確保 `except` 分支 100% 綁定有效型別。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格 (Meso)** | `core_v2/sub_module_design/{filesystem/vfs,metadata/config,surface/cli,surface/sdk,surface/composition_and_bootstrap}.md` | Modify | 1:1 同步 `config.local`/`storage.local`、`group_summaries`、`register_compiled_module_surface_meta` 與 Option 說明 |
| **交接與路線圖** | `core_v2/{ROADMAP,handoff}.md` | Modify | 刷新 14 協議、Wave 1 完封、`dev.md` Active 與最新基線 |
| **1.x 知識庫** | `docs/<Category>/*.md` | N/A | 嚴守潔淨室排除邊界，零異動 |
| **微觀註解** | 受異動 `core_v2/**/*.py` | Modify | 維持 Agent-First 繁中 Docstring 與 Why-Driven 註解 |
| **發布日誌** | `CHANGELOG.md` | Modify | 於 P07 結案時追加本計畫摘要 |

- **決策定稿**：**[P04:DR-01]** 立即派發盲眼 `Pre-Code Analyze Gate` 審核本規格，通過後依 `TASK-01` → `TASK-02` → `TASK-03` → `TASK-04` → `TASK-05` → `TASK-DOC` 順序落地。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01（FR-01 + FR-02 路徑乾淨切換與 Python 3.11 守門）**：前置更新母倉 `ys_codebase/config/core/contribute.json` 並經 `yscb.py gitignore sync` 同步根 `.gitignore` 雙列規則；切換 `core_v2/` 全數 `.config.local`/`.storage.local` 目錄引用與測試並對齊三處保留 ID 集合；修復 `yscb.py:836` 並於 `verify_repo_meta.py` 新增 UTF-8 位元組精確切片 Python 3.11 f-string 反斜線守門
- [x] **TASK-02（FR-03 `[Launcher Update]` 與 `self-update` 同源推導及 `.sha256`）**：修復 `entrypoint.py` 與 `yscb.py` 統一依 `local > core > base` 有效 provider 推導 `yscb.py` 來源並放行 `_BootstrapSecurityError`；於 `dev/releaser.py` 補寫 `module.release://yscb.py.sha256`；更新 `_cli_e2e_suite.py` 與 `test_release.py` 並補齊正負向回歸測試
- [x] **TASK-03（FR-04 CLI `--help` 群組摘要與 1.x 排版對標）**：擴充 `Module`/`TaskGroup`、`manifest.py`、`config/__init__.py`、`ModuleTasksIndex`、`factory.py`（3 處 `replace`）、`parser.py`、`HelpRenderer`、`CoreSystemModule`（含 `to_yscb_module` 透傳）與 `DevModule` 群組摘要與 1.x 排版，並補齊單元與 E2E 測試
- [x] **TASK-04（FR-05 雙端延遲匯入啟動加速）**：於 `core_v2/yscb.py` 與 `entrypoint.py` 實作冷路徑模組延遲匯入，更新 `test_core_architecture.py` 最小白名單並實測確認 `yscb` 模組載入量降 103 支、`core.surface.cli` 零提前拉入 `installer`/`sdk.advanced`
- [x] **TASK-05（FR-06 內建指令人類輸出美化、`.cache` 探測遷移與 `dev` 收邊）**：升級 `SystemResultView.render_text()`（`--json` 與 `inspect` 零破壞）、將 `.yscb_schemas_probed` 遷至 `.cache/core/schema_probes.json`、修復 `dev/releaser.py:493` 複用 `has_control_chars` 與補齊 `dev/manifest.json` 並補齊回歸測試
- [x] **TASK-DOC（FR-07 活規格 1:1 對齊、SSOT 刷新與測試殘留清理）**：同步 5 份活規格（含 `composition_and_bootstrap.md:78` 正名 14 協議）、刷新 `core_v2/{ROADMAP,handoff}.md` 精確 LOC、清除 4 處測試註解殘留 `COALESCE` 並通過全量自動化驗證與 Pre-UX Round 2 盲審（`REVIEW_STATUS: PASSED`）

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-04 | Minor | 於 Linux 執行全量 119 支 `dev test core --all-scopes --no-check` 時，額外曝露 3 支前序已封存計畫（`6c50939` `sub_02` 移除敵對防禦／`047fe69` `sub_06`）於 Windows 端未執行到之 POSIX 專屬舊斷言（`test_vfs_storage_space.py:3169, 3671` 與 `_runtime_daemon_suite.py:2584`） | 嚴守 `AGENTS.md` §1.3 次要障礙紀律未擅自刪除或放寬非範疇既有測試，呈遞於 `P06_test_plan.md` `UX-02` 請開發者裁定是否於結案前順手對齊或另登 `TODO` |
