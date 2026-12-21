# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：AST 2.0 完備性、v1 多語言平權與效能加固 (`sub_08_ast_v2_parity_and_perf`)  
> 建立日期：2026-12-21  
> 所屬主計畫：`2026_12_20_1805_ast_v2_engine`  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 點路徑修復與 `resolve_uri` (`A5`) | 全線移除 `.lstrip("./")` 改為前綴剝除 `removeprefix("./")` 迴圈並於 `l0_service` 委派 `ctx.resolve_uri(raw)`，支援 `.agents/`、`.github/` 與 `caller_cwd` | P0 | [P00:DR-04] |
| **FR-02** | Markdown `section` 全段 span 與無標題兜底 (`A6`) | `markdown.scm` 捕獲外層 `(section ...)` 使 `SymbolNode.span` 含完整章節本文；無標題 `.md` 產出兜底 `doc_section` | P0 | [P00:DR-04] |
| **FR-03** | 多空間 M:N、`since_gen` 與預設 `("/source",)` (`A7`) | `SchemaMigration(version=2)` 建 `file_spaces` 表；重疊空間互不覆寫；`clean -s` 精準清空間並回報 `spaces_cleaned`；`QueryNodesInput` 增 `since_gen`；預設 `spaces=("/source",)` | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-04** | `body_only` 保 `folded_groups` 與真增量 (`B1`) | `body_only` 不級聯誤刪 `folded_groups`、不讀全庫且保留真實 `IMPORTS` span；子空間 `--rebuild` 不清空他空間之 `folded_groups`/`import_bindings` | P0 | [P00:DR-01] |
| **FR-05** | `__file__` 檔案級節點遍歷 (`B2`) | `symbols` 寫入 `{file}::__file__`（`kind="file"`），打通 `traverse <file> -k imports`、頂層呼叫與無標題 Markdown 參照 | P0 | [P00:DR-03] |
| **FR-06** | C/C++ `.h/.hpp` 原型與多語言 v1 平權 (`B3` + P1) | 補齊 C++ 標頭函式原型/基底類/別名、TS `private`/`#private`/`require`/arrow export、Python `@staticmethod`/`self.field`/首行 docstring、`IMPLEMENTS` 邊修正、泛型 `<T>` 剝除、wildcard/dotted import 消歧、跨目錄 header-impl 配對 | P0 | [P00:DR-04] |
| **FR-07** | 查詢/選擇器/切片/同步與快取修復 (P1) | 修復 `-v internal`、`fn`/`func`/`def` 別名、重載切片與裸選擇器多載切片、`skeleton` 多行簽名、非 UTF-8 byte span、`outline -m` 先找姊妹檔、自呼叫與方向過濾、多型 `partial` 展開、`InlineGrammarSpec.query_files`/`LanguageSpec.spaces`/`post_parse_tasks` 錯誤回報、`from_gen==0` 幽靈清理、`ast_config_hash` 與 `ts.Query`/`ts.Parser` 快取 | P1 | [P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 查詢 `.agents/skills/auto/SKILL.md` 或於子目錄執行相對路徑 `outline` | 不剝除前導 `.`，透過 `ctx.resolve_uri` 精準讀取 |
| **EC-02** | 編輯 C# `partial class` 方法體觸發 `body_only` | `folded_groups` 完整保留，`outline -m` 與 `resolve` 100% 等價 `--rebuild` |
| **EC-03** | 重疊空間 `ast/source` 與 `custom/docs` 共存並對 `custom/docs` 執行 `clean -s` | `file_spaces` 僅移除 `custom/docs` 關聯，`ast/source` 檔案與符號完好無損 |
| **EC-04** | 安裝新語言貢獻或變更 `post_parse_tasks` 後執行 `ast sync` | `ast_config_hash` 變更觸發自動重解析而非 `noop` |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 效能 | `ts.Query` 與 `ts.Parser` 跨檔快取；`body_only` 不呼叫全庫 `load_link_projections` |
| **NFR-02** | 架構純淨度 | 維持 `[DN-AST-01]` 零遮蔽、零語言分支 `if lang_id ==`、零 `Any`/`print`/`getattr` |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `PRAGMA foreign_keys = ON` 在 `ModuleDatabase` 預設啟用，`DELETE FROM symbols` 會級聯清除 `folded_groups`，故 `body_only` 更新前必須先快照並回填該檔之 `folded_groups`。
- **`[!NOTE]`** `parse_selector` 不可直接對參數列做 `inner.split(",")`，必須使用尊重 `<...>` 括號層級之切分器。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
Track 8A (L0): queries/*.scm + contributes/ast.json + parsers/* + grammar_registry (Query/Parser cache) + l0_service (resolve_uri) + slicer
Track 8B (L1): sdk.py (since_gen, spaces_cleaned, ("/source",)) + store.py (v2 file_spaces + __file__) + linker.py (true body_only + generic strip) + sync_engine.py + selector.py + engine.py
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/ast/assets/queries/{markdown,cpp,python,javascript,typescript,markdown.regions}.scm` & `contributes/ast.json` | Modify | Markdown `section` span、C++ 原型與基底類、Python 首行 docstring、JS/TS 規則與 `#private` |
| `core_v2/yscb/source/ast/ast_engine/{grammar_registry,l0_service,slicer}.py` & `parsers/*.py` | Modify | `ts.Query`/`ts.Parser` 快取、`resolve_uri`、UTF-8 歸一、TS/Py/IMPLEMENTS/切片/區域修復 |
| `core_v2/yscb/source/ast/{sdk,module_entry}.py` & `ast_engine/{store,linker,sync_engine,selector,engine}.py` | Modify | `file_spaces` v2 遷移、`since_gen`、`__file__`、真 `body_only`、選擇器與查詢/同步修復 |
| `core_v2/yscb/source/ast/tests/*.py` | Modify | 補齊全部 P0/P1 回歸與基準測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `SchemaMigration(version=2)` 保留 `files.space_key` 欄位作為相容主歸屬並新增 `file_spaces(file_path, space_key)` 多對多表，確保既有 DB 無痛遷移且所有空間過濾統一 JOIN `file_spaces`。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
@dataclass(frozen=True, slots=True)
class QueryNodesInput:
    ...
    since_gen: Optional[int] = None

@dataclass(frozen=True, slots=True)
class AstIndexUpdatedPayload:
    ...
    spaces_cleaned: tuple[str, ...] = ()
```

- **錯誤與例外契約 (Error & Exception Contracts)**：`post_parse_tasks` 失敗與錯誤改為寫入 `ParseFilesOutput.errors` 不再靜默吞掉；`query_regions` 遇非 Tree-sitter 語言回傳空 `regions` 而非例外崩潰。
- **階段決策紀錄**：`[P03:DR-01]` 新增欄位皆提供向後相容預設值，不破壞既有 SDK 呼叫端。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-07 完整覆蓋審計報告 6 項 P0 與 23 項 P1
- [x] **邊界防護**：EC-01 ~ EC-04 皆設計專屬回歸斷言
- [x] **依賴純淨**：零新增依賴、零語言分支、維持 `[DN-AST-01]`
- **靈魂拷問與防護解法**：預設空間切為 `("/source",)` 時，測試環境若僅註冊單一自訂空間（如 `ast/source`），`SpaceRegistry` 聯集 `/source` 會自動包含 `ast/source`；仍於 `normalize_space_id` 完整相容顯式指定 `"ast/source"`。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/yscb/source/ast/README.md` | Modify | 若預設空間或新參數異動則同步說明 |
| **微觀註解** | 源碼檔案 Docstrings | Modify | 同步 `since_gen`、`file_spaces` 與快取註解 |

- **決策定稿**：**[P04:DR-01]** 採 Track 8A（L0）與 Track 8B（L1）零重疊並行實作，完成後於 `core_v2/` 實機 `dev build ast` → `install ast@build` → `dev test ast --all-scopes` 與母倉實機查詢驗證。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：Track 8A — L0 查詢檔、多語言解析器、區域/切片器與 `ts.Query`/`ts.Parser` 快取加固（FR-01, FR-02, FR-06, FR-07）
- [x] **TASK-02**：Track 8B — L1 SQLite v2 `file_spaces`、`__file__`、真 `body_only`、連結器、選擇器與查詢/同步加固（FR-03, FR-04, FR-05, FR-06, FR-07）
- [x] **TASK-03**：於 `core_v2/` 實機建置安裝 `ast@build`、執行全量 `dev test ast --all-scopes` 與實機狗食回歸

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | `l0_service.py` 對無 scheme 相對路徑若一律走 `ctx.resolve_uri(raw)`，在測試沙盒 `caller_cwd` 位於受保護 `yscb://` 時會被拒絕；改為先嘗試 `ctx.resolve_uri(raw)`（若存在則採納 `caller_cwd`），失敗時回退 `project://{_strip_dot_slash(raw)}` | 已於 `l0_service.py` 收斂並通過驗證 |
