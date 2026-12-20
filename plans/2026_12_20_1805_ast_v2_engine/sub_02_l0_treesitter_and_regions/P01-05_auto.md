# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：L0 通用雙層 Tree-sitter 驅動、語法區段引擎與 7 內建語言自我注入 (`sub_02_l0_treesitter_and_regions`)  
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
| **FR-01** | 零特例雙層 Tree-sitter 驅動 | `ast_engine/parsers/treesitter_driver.py` 支援主層與 `InlineGrammarSpec` 行內層解析、通用符號樹組裝（含 `eof_container_nodes`、`out_of_line_qualified_defs`、可見度規則、`receiver_aliases` 預扣 `arg_count`、角色化 `SymbolDetail`、選配 `parts`、`ImportSpec` 與 `RelationEdge`）。 | P0 | [P00:DR-01] |
| **FR-02** | `.regions.scm` 通用區段引擎 | 支援 `@region.<kind>`、`@attr.<key>`、`@span.<key>`、`#set! attr.<key> "<val>"`、雙層行內座標平移、外層優先排序 `(start_byte, -end_byte)` 與單趟堆疊 `parent_index` 計算，並可依 `kinds` 過濾。 | P0 | [P00:DR-03] |
| **FR-03** | 三顆正交指紋雜湊 | 實作 `compute_content_hash`、`compute_decl_sig_hash`（排除函式體／註解／行號）與 `compute_semantic_hash`（去註解與空白之 AST Token 雜湊，同時計算檔級與符號級 `semantic_hash`）。 | P0 | [P00:DR-02] |
| **FR-04** | 7 套內建語言查詢檔與自我注入 | 建立 `assets/queries/{python,csharp,cpp,c,typescript,javascript,markdown}.scm` 與對應 `*.regions.scm` + `markdown.inline.regions.scm`，透過 `contributes/ast.json` 零特例自我注入。 | P0 | [P00:DR-01] |
| **FR-05** | `ast.parse_files` 與 `ast.query_regions` 任務 | 於 `module_entry.py` 開放 `ast.parse_files` 與 `ast.query_regions`（`cli=None`, `lock=None`, `HYBRID`），支援 VFS URI/路徑、`inline_content` 免落檔解析與顯式 `language`（含 `extensions=()` 方言）。 | P0 | [P00:DR-01] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `inline_content` 指定 `extensions=()` 方言（如 `aw-markdown`）或未知語言 | 依 `FileParseItem.language` 查 `get_language_by_id`；未知語言或缺失檔記入 `output.errors[target]` 不中斷整批其餘項目。 |
| **EC-02** | 批次輸入超過 `AstConfig.max_batch_size` | 拒絕並拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED)`。 |
| **EC-03** | 同作用域多載方法（如 C# `Open()` vs `Open(string, int)`）與同名重複標題（Markdown） | 多載以 `(norm_param_types)` 區分 Canonical ID；仍同簽名者以 `#2`、`#3` 序號消歧，不覆蓋節點。 |
| **EC-04** | Markdown 區塊內含多行段落／Frontmatter／任務清單勾選框與行內反引號／連結 | 行內層座標精準平移回整檔位元組與 1-based 行列，嵌套於 `list_item` 下取得正確 `parent_index`。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 純淨與靜態門禁 | `treesitter_driver.py` 零 `if language == "..."`；`dev check ast` 0 FAIL / 0 WARN；`0 ResourceWarning`。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `tree-sitter 0.26.0` 使用 `QueryCursor(query).matches(node)` 與 `query.pattern_settings(pat_idx)` 讀取 `#set!` 指令。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
ScopedVfs / inline_content -> L0Dispatcher -> TreeSitterDriver (block + inline Grammar + .scm / .regions.scm)
  -> FileSymbolGraph (SymbolNode + ImportSpec + RelationEdge + SyntaxRegion + 3 hashes)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/ast/ast_engine/hashing.py` | New | 三顆正交雜湊（`content_hash` / `decl_sig_hash` / `semantic_hash`）與符號契約投影 |
| `core_v2/yscb/source/ast/ast_engine/parsers/__init__.py` | New | 解析器子套件 |
| `core_v2/yscb/source/ast/ast_engine/parsers/treesitter_driver.py` | New | 零特例雙層 Tree-sitter 驅動、`.regions.scm` 區段引擎、符號／匯入／呼叫提取 |
| `core_v2/yscb/source/ast/assets/queries/*.scm` | New | 7 語言符號查詢檔、7 語言 `.regions.scm` 與 `markdown.inline.regions.scm`（共 15 檔） |
| `core_v2/yscb/source/ast/contributes/ast.json` | Modify | 自我注入 7 大內建 Tree-sitter 語言宣告式規則 |
| `core_v2/yscb/source/ast/module_entry.py` | Modify | 掛載 `ast.parse_files` 與 `ast.query_regions` 並整合 `VFS` 載入 `.scm` 快取 |
| `core_v2/yscb/source/ast/tests/test_l0_treesitter_and_regions.py` | New | 7 語言 L0 提取、雙層 Markdown 區段（S03）、雜湊恆等性與 `WorkspaceTestFixture` 測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 查詢檔內容透過 `ScopedVfs.read_text(str(uri))` 讀取並於 `AstModule` 執行期記憶體字典快取（零 `functools.lru_cache`、零裸 `open()`），支援任意外部模組 `module://<other>/assets/queries/*.scm` 平權注入。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# ast_engine/hashing.py
def compute_content_hash(source_bytes: bytes) -> str: ...
def compute_decl_sig_hash(imports: tuple[ImportSpec, ...], is_barrel: bool, exported_names: tuple[str, ...], root_nodes: tuple[SymbolNode, ...]) -> str: ...
def compute_cst_semantic_hash(root_node: object, source_bytes: bytes) -> str: ...

# ast_engine/parsers/treesitter_driver.py
class TreeSitterDriver:
    def __init__(self, registry: GrammarRegistry, query_loader: Callable[[str], str]) -> None: ...
    def extract_regions(self, lang: RegisteredLanguage, file_path: str, source_bytes: bytes, *, kinds: tuple[str, ...] = ()) -> tuple[SyntaxRegion, ...]: ...
    def parse_file(self, lang: RegisteredLanguage, file_path: str, source_bytes: bytes, *, include_parts: bool = False, include_regions: bool = False, region_kinds: tuple[str, ...] = ()) -> FileSymbolGraph: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：批次超限拋 `CODEC_VALIDATION_FAILED`；單檔讀取或語法載入錯誤收斂於 `Output.errors[target]`。
- **階段決策紀錄**：`[P03:DR-01]` `TreeSitterDriver` 依賴抽象 `query_loader: Callable[[str], str]` 以便 `LogicalTestFixture` 零 `ScopedVfs` 獨立單測。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 全數涵蓋 `ast.md` L0 契約與 `S03` 場景。
- [x] **邊界防護**：EC-01 ~ EC-04 覆蓋 `aw-markdown` 獨立方言、批次上限、多載／重複標題 ID 與雙層座標平移。
- [x] **依賴純淨**：零硬編碼語言分支、零裸檔 I/O。
- **靈魂拷問與防護解法**：實機探測已確認 `tree-sitter-markdown 0.5.1` 節點名，避免 `.scm` 查詢編譯失敗。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **微觀註解** | `hashing.py`、`treesitter_driver.py` | Modify | 清晰標註零特例驅動、雙層座標平移與雜湊不變量 |

- **決策定稿**：**[P04:DR-01]** 確認 `sub_02` 規格定稿，立即進入實作。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `ast_engine/hashing.py` 三顆正交雜湊與契約投影
- [x] **TASK-02**：實作 `ast_engine/parsers/treesitter_driver.py` 通用雙層 Tree-sitter 驅動與 `.regions.scm` 區段引擎
- [x] **TASK-03**：撰寫 7 語言 `.scm` + `.regions.scm` + `markdown.inline.regions.scm` 並自我注入至 `contributes/ast.json`
- [x] **TASK-04**：於 `module_entry.py` 掛載 `ast.parse_files` 與 `ast.query_regions`，撰寫 `test_l0_treesitter_and_regions.py` 並跑通 `/tmp` 測試守門

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | 將 `.regions.scm` 與通用 CST 輔助進一步拆分為 `parsers/regions.py` 與 `parsers/ts_helpers.py`，保持單檔精簡可讀；另將 `dev/sandbox_provisioner.py` 影子 venv `.pth` 升級為 `site.addsitedir(...)` 以原生相容多跳 `.pth` 與可編輯套件。 | 已落盤並通過 `dev check` 與全測試 |
