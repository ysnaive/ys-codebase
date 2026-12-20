# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Tier 1 測試沙盒基建與 ast 2.0 骨架契約 (`sub_01_tier1_toolchain_and_ast_scaffold`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `Dev 2.0` Tier 1 測試沙盒與 Worker Python 解析 | `sandbox_provisioner.py` 依模組閉包 `pip_dependencies` 與 `venv_group` 計算標準 `<group>_py<maj><min>_<digest16>`，自 `yscb.venv://` 定位已就緒環境；`tester.py` 以該 `.venv` Python 執行 Tier 1 模組探索與單測，`WorkspaceTestFixture` 透過輕量非符號連結影子 `.venv` 掛載進沙盒。 | P0 | [P00:DR-01] |
| **FR-02** | `ast 2.0` 模組骨架與 `[DN-AST-01]` 合規 | 建立 `core_v2/yscb/source/ast/`（無根 `__init__.py`、無 `ast/` 子目錄）、`manifest.json` v2（`venv_group: "ast"`、8 顆 `tree-sitter*`、零 `networkx`）、`configurable/config.project.json.tmpl`、`contributes/ast.json` 與薄路由 `module_entry.py`，通過 `dev check ast`（0 FAIL / 0 WARN）與 `dev build ast`。 | P0 | [P00:DR-02] |
| **FR-03** | `yscb.ast.sdk` 公開純唯讀契約與 `parse_selector` | 完整實作 `sdk.py` 所有值物件（`Span` 含尾端換行收斂、`SyntaxRegion`、4 類 `SymbolDetail` 鑑別 Union、`SymbolNode`、`ImportSpec`、`RelationEdge`、`FileSymbolGraph`）、`parse_selector`（區分 `file::fqn` 與 C++ `Outer::Inner`）、`AstContributesSpec`、`AST_EXTENSION_POINTS`（雙扁平）、`AstConfig`、10 支 `TaskRef`、`AST_INDEX_UPDATED_EVENT` 與 `ast_engine/models.py` 身分同一重匯出。 | P0 | [P00:DR-02] |
| **FR-04** | `GrammarRegistry` 與 `QueryCursor` 適配 | 實作 `ast_engine/grammar_registry.py`：解析雙扁平 `Contributes` 聚合結果、按 `lang_id` 與副檔名雙軌索引、將 `extensions=()` 方言排除出 L1 副檔名白名單、以 `importlib` + `inspect.getattr_static` 延遲載入 Grammar 並封裝 `tree-sitter 0.26` `QueryCursor` 查詢介面，提供 `normalize_space_id` 裸名補 `'/'` 輔助。 | P0 | [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 宿主尚無對應 Tier 1 `.venv`（如未安裝）時執行 `dev test` | `sandbox_provisioner` 回傳 `tier1_python_host_path=None`，安全退回 `sys.executable`，不影響 Tier 0 模組與契約探索。 |
| **EC-02** | `parse_selector` 收到空字串、缺少限定名、或 C++ `Outer::Inner::Step` 撞上檔案前綴 `src/a.cpp::Outer::Inner::Step` | 空字串／缺限定名拋出 `ValueError`；僅左側含 `/`、`\`、`://` 或 `.` 時切為 `file_prefix`，C++ 命名空間完整保留。 |
| **EC-03** | `Span` 尾端換行導致 `end_col == 0` 且 `end_byte > start_byte` | 建構工廠函式 `make_span_from_points` 自動將 `(end_line, end_col)` 收斂回前一行行尾，確保 `line_count` 精確。 |
| **EC-04** | 外部模組宣告 `extensions=()` 方言（如 `aw-markdown`）或缺少特定 `tree-sitter-*` 套件 | `GrammarRegistry.get_language_by_id("aw-markdown")` 正常命中，`indexed_extensions()` 不受影響；缺套件時 `available_grammars` / `missing_grammars` 精確回報而非啟動崩潰。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 靜態紅線 | `dev check dev` 與 `dev check ast` 皆 0 FAIL / 0 WARN；零 `Any`、`print`、`getattr`、`assert`、`open()`、`pathlib.Path`、`pickle`、`networkx`；Python 3.11+ 相容；0 `ResourceWarning`。 |
| **NFR-02** | 標準庫保護 | 在 `sys.path` 含模組根目錄時，`import ast` 100% 指向 Python 標準庫 `ast`；`yscb.ast.sdk` 與 `ast_engine.models` 型別物件身分 `is` 相同。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `core.compile_contracts` 先以 Tier 0 `sys.executable` 載入 `module_entry.py`，因此 `module_entry.py` 與 `grammar_registry.py` 頂層絕不可 eager import `tree_sitter`。
- **`[!NOTE]`** `dev/sandbox_provisioner.py` 必須維持 100% 純 `ScopedVfs` + `ctx.run_process`（零 `pathlib.Path`/`os.path`）以維持 `dev check dev` 零豁免。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
dev test ast -> sandbox_provisioner (yscb.venv:// lookup -> shadow .venv via venv --copies + .pth)
             -> tester.py (launches worker with tier1_python_host_path)
ast/sdk.py (yscb.ast.sdk SSOT) <- ast_engine/models.py <- grammar_registry.py <- module_entry.py
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/dev/dev/sandbox_provisioner.py` | Modify | 新增 Tier 1 環境雜湊推算、`yscb.venv://` 查尋與輕量影子 `.venv` 物化 |
| `core_v2/yscb/source/dev/dev/tester.py` | Modify | 使用 `tpl.tier1_python_host_path` 啟動 Worker 並於克隆沙盒時補建影子 `.venv` |
| `core_v2/yscb/source/dev/tests/test_dev_sandbox_and_tester.py` | Modify | 補齊 Tier 1 環境雜湊與影子 `.venv` 測試（歸戶既有子系統測試檔） |
| `core_v2/yscb/source/ast/manifest.json` | New | Tier 1 `manifest.json` v2（`venv_group: "ast"`、8 顆 `tree-sitter*`） |
| `core_v2/yscb/source/ast/sdk.py` | New | `yscb.ast.sdk` 完整純唯讀契約、DTO、`parse_selector`、雙扁平擴充點與 10 `TaskRef` |
| `core_v2/yscb/source/ast/ast_engine/__init__.py` | New | 內部套件標記 |
| `core_v2/yscb/source/ast/ast_engine/models.py` | New | 反向重匯出 `yscb.ast.sdk` 確保型別唯一身分與 `Span` 建構輔助 |
| `core_v2/yscb/source/ast/ast_engine/grammar_registry.py` | New | `Contributes 2.0` 語言聚合、`lang_id`/副檔名雙索引、延遲載入與 `QueryCursor` 封裝 |
| `core_v2/yscb/source/ast/module_entry.py` | New | `AstModule(Module)` 宣告擴充點、`AstConfig` 與初始 `ast.status` 路由 |
| `core_v2/yscb/source/ast/configurable/config.project.json.tmpl` | New | 預設 `AstConfig` 範本 |
| `core_v2/yscb/source/ast/contributes/ast.json` | New | 基礎空間 `["/source"]` 初始貢獻骨架（10 語言於 `sub_02`/`sub_03` 填入） |
| `core_v2/yscb/source/ast/tests/test_sdk_and_registry.py` | New | `Span`、`parse_selector`、`DataclassCodec`、`GrammarRegistry` 與 `[DN-AST-01]` 測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 影子 `.venv` 於 `clone_template_for_worker` 時略過複製 `.venv` 目錄，改於新沙盒直接執行 0.3s `python -m venv --without-pip --copies` ＋ `.pth` 寫入，確保 POSIX `+x` 權限完整且零 200MB 磁碟浪費。
- **[P02:DR-02]** `ast_engine/grammar_registry.py` 同時提供 `run_query_matches(language, query_src, root_node)` 與 `run_query_captures(...)` 統一封裝 `tree_sitter.QueryCursor`，讓 `sub_02` 驅動程式與版本差異完全解耦。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# dev/sandbox_provisioner.py
@dataclass(frozen=True, slots=True)
class Tier1VenvMirrorSpec:
    env_dirname: str
    host_meta_uri: str
    host_site_packages_phys: HostPath
    host_python_phys: HostPath

def discover_tier1_venv_specs(ctx: TaskContext, closure_manifests: Sequence[Mapping[str, object]]) -> tuple[Tier1VenvMirrorSpec, ...]: ...
def materialize_shadow_venvs(ctx: TaskContext, yscb_dir_uri: str, specs: Sequence[Tier1VenvMirrorSpec]) -> None: ...

# ast/sdk.py (yscb.ast.sdk)
def parse_selector(expr: str) -> ParsedSelector: ...
AST_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]]
AST_INDEX_UPDATED_EVENT: Final[EventMetadata[AstIndexUpdatedPayload]]

# ast/ast_engine/grammar_registry.py
def normalize_space_id(raw: str) -> str: ...
class GrammarRegistry:
    @classmethod
    def from_contributes(cls, spec: AstContributesSpec) -> GrammarRegistry: ...
    def get_language_by_id(self, lang_id: str) -> Optional[RegisteredLanguage]: ...
    def match_extension(self, file_path: str, space_id: Optional[str] = None) -> Optional[RegisteredLanguage]: ...
    def indexed_extensions(self) -> frozenset[str]: ...
    def probe_grammars(self) -> tuple[tuple[str, ...], tuple[str, ...]]: ...
    def load_ts_language(self, grammar_ref: str) -> object: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：`parse_selector` 空字串或缺失限定名拋 `ValueError`；`load_ts_language` 無法匯入套件或無對應函式拋 `YscbError(ErrorCode.DEPENDENCY_MISSING | ErrorCode.BUSINESS_FAILURE)`。
- **階段決策紀錄**：`[P03:DR-01]` `OutlineOutput` / `SlicePartsOutput` / `StatusOutput` / `SyncOutput` / `CleanOutput` / `QueryNodesOutput` / `TraverseEdgesOutput` 之 `render_text()` 於 `sdk.py` 即提供乾淨可用之初版實作，後續 `sub_03` / `sub_05` 再按場景精修。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-04 皆已對齊 `P00` 決策與 `ast.md`。
- [x] **邊界防護**：EC-01 ~ EC-04 皆涵蓋缺 `.venv` 降級、選擇器非法輸入、換行收斂與缺 Grammar 探測。
- [x] **依賴純淨**：零修改 `Core 2.0` 內核、`dev` 維持零規則豁免、`ast` 零 `Any`/`getattr`/`networkx`/`pickle`。
- **靈魂拷問與防護解法**：`dev test` 於 Linux `/workspace` (`virtiofs`) 無法建立 `venv` `lib64` symlink，故跑測均於 `/tmp` (`overlay`) 進行，同時在 Windows NTFS 亦 100% 原生相容。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/yscb/source/ast/README.md` | N/A (`sub_06`) | 統一於 `sub_06` 撰寫完整模組手冊 |
| **專題手冊** | `core_v2/_meta/sub_module_design/ast/ast.md` | N/A (已校準) | 已於 `5780430` 完成規格校準 |
| **設計決策** | `docs/<Category>/DESIGN_NOTES.md` | N/A | 1.x `docs/` 維持零觸碰 |
| **微觀註解** | 源碼檔案 Docstrings | Modify | 全數新建與修改之公開類別與函式具備簡明 Docstring |
| **發布日誌** | `CHANGELOG.md` | N/A (`sub_06`) | 統一於主計畫收口時記錄 |

- **決策定稿**：**[P04:DR-01]** 確認 `sub_01` 規格定稿，立即進入實作。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `dev/sandbox_provisioner.py` 與 `dev/tester.py` Tier 1 `.venv` 解析與影子環境物化，補齊 `dev` 單元測試
- [x] **TASK-02**：建立 `ast` 骨架、`manifest.json` v2、`configurable/config.project.json.tmpl`、`contributes/ast.json` 與完整 `sdk.py`（`yscb.ast.sdk`）
- [x] **TASK-03**：實作 `ast_engine/{__init__,models,grammar_registry}.py` 與初始 `module_entry.py`
- [x] **TASK-04**：撰寫 `ast/tests/test_sdk_and_registry.py`，執行 `dev check`、`dev build` 與 `/tmp` 自動化測試守門

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | `yscb.venv://` 受 Core `ScopedVfs` 唯讀隔離保護，改由授權內核任務 `core.env.list` 查詢宿主 Tier 1 環境；另於 64 位元 Linux `venv.create(symlinks=False)` 後清除冗餘 `lib64` 符號連結，確保沙盒 `vfs.delete` 零阻擋。 | 已落地於 `sandbox_provisioner.py` 並實測通過 |
| TASK-03 | Minor | `AggregatedContributes` 透過 `has_point`/`decode_point` 強型別解碼扁平擴充點；`grammar_registry` 缺套件錯誤改用既有 `ErrorCode.BUSINESS_FAILURE`。 | 已落地於 `grammar_registry.py` 並實測通過 |
