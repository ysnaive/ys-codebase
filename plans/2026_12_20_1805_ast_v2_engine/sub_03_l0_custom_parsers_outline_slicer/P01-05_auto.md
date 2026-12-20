# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：L0 自注入非 Tree-sitter 解析器、後處理管線、大綱與無損切片 (`sub_03_l0_custom_parsers_outline_slicer`)  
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
| **FR-01** | 自注入 `html`/`css`/`spice` 批次解析 `@task` | 實作 `ast.parse_html`、`ast.parse_css`、`ast.parse_spice`（`cli=None`），支援 SPICE `+` 續行、`.subckt`/`.ends` 巢狀、`.model`、`.param`、`.include` 匯入與 `X...` 呼叫邊，並經 `contributes/ast.json` `parser_task` 零特例註冊。 | P0 | [P00:DR-01] |
| **FR-02** | `post_parse_tasks` 三護欄管線與 `ast.refine_markdown` | `L0Service.parse_files` 按拓撲序批次調用 `post_parse_tasks` 並於事後統一重算 `decl_sig_hash`；`query_regions` 100% 略過 `post_parse_tasks`；`ast.refine_markdown` 提取非圍欄 Markdown 反引號與連結為 `EdgeKind.REFERENCES`。 | P0 | [P00:DR-01] |
| **FR-03** | `ast.outline` 三維正交過濾與純 L0 渲染 | 實作 `yscb ast outline <files...> [-v] [-b] [-k] [--no-doc]`，支援容器節點保留、首行 `doc_summary` 與 `OutlineOutput.render_text()`。 | P0 | [P00:DR-02] |
| **FR-04** | `ast.slice_parts` 與 `SKELETON` 真實行號跳接 | 實作 `yscb ast slice <targets...> [-p ...] [--raw]`，對 `<path>::<fqn>` 走純 L0 即時切片；`skeleton` 折疊方法體、保留 docstring 並輸出精確原檔 `1-based` 行號標尺（對齊 `S01`）。 | P0 | [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | SPICE 出現未閉合 `.subckt` 或多行 `+` 續行與行內 `;`/`$` 註解 | 正常收斂至檔尾不崩潰，正確歸併續行與前導 `*` 註解為 `doc_summary`。 |
| **EC-02** | `ast.slice_parts` 查詢不存在符號或缺失特定 slot（如無 `doc`） | 單筆標記 `SlicedPartItem.error` 且 `SlicePartsOutput.exit_code() == 1`，不中斷整批其餘項目。 |
| **EC-03** | `ast.query_regions` 針對掛載了 `post_parse_tasks` 之語言（如 `markdown`）執行 | 嚴格零呼叫 `post_parse_tasks`，確保快路徑純淨。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 靜態與純淨度 | `dev check ast` 0 FAIL / 0 WARN；`ast status` 回報 10 種內建語言全數就緒；`0 ResourceWarning`。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `ctx.call` 呼叫同模組 `ast.parse_*` / `ast.refine_markdown` 時，這些內部 `@task` 必須宣告 `lock=None` 與 `cli=None`，避免任何鎖重入或 CLI 噪音。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
L0Service.parse_files -> (TreeSitterDriver | ctx.call(parser_task)) -> ctx.call(post_parse_tasks...) -> seal decl_sig_hash
ast.outline / ast.slice_parts -> L0Service.parse_files(include_parts=True) -> slicer.py -> HumanRenderable
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/ast/ast_engine/parsers/custom_parsers.py` | New | `parse_html_items`、`parse_css_items`、`parse_spice_items` 與 `refine_markdown_items` |
| `core_v2/yscb/source/ast/ast_engine/slicer.py` | New | 三維正交大綱過濾器、L0 選擇器匹配器與 8-slot（含 `SKELETON`）無損切片器 |
| `core_v2/yscb/source/ast/ast_engine/l0_service.py` | Modify | 接入 `parser_task` 與三護欄 `post_parse_tasks` 批次委派 + `outline`/`slice_parts` 協調 |
| `core_v2/yscb/source/ast/contributes/ast.json` | Modify | 自我注入 `html`/`css`/`spice`（`parser_task`）與 `markdown`（`post_parse_tasks`） |
| `core_v2/yscb/source/ast/module_entry.py` | Modify | 掛載 `ast.outline`、`ast.slice_parts` 與 4 支 `cli=None` 內建解析／精煉 `@task` |
| `core_v2/yscb/source/ast/tests/test_l0_custom_outline_slicer.py` | New | `html`/`css`/`spice`、`ast.refine_markdown`、`outline` 與 `slice -p skeleton`（`S01`）測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `slicer.py` 實作 `SKELETON` 折疊時按原始位元組偏移切分並逐行追蹤原檔行號，對無 docstring 之單行函式頭於同行尾加 ` ...`，有 docstring 之方法保留 docstring 後於下一行補縮排 `...`，精準還原 `S01` 範例輸出。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# ast_engine/parsers/custom_parsers.py
def parse_html_items(req: CustomParseInput) -> ParseFilesOutput: ...
def parse_css_items(req: CustomParseInput) -> ParseFilesOutput: ...
def parse_spice_items(req: CustomParseInput) -> ParseFilesOutput: ...
def refine_markdown_items(req: PostParseRefineInput) -> ParseFilesOutput: ...

# ast_engine/slicer.py
def build_file_outline(graph: FileSymbolGraph, req: OutlineInput, *, partial_siblings_by_fqn: Optional[Mapping[str, tuple[PartialSiblingHint, ...]]] = None) -> FileOutline: ...
def find_symbols_in_graph(graph: FileSymbolGraph, sel: ParsedSelector) -> list[SymbolNode]: ...
def slice_symbol_part(source_bytes: bytes, node: SymbolNode, part: SlicePartKind) -> tuple[str, Span, tuple[int, ...]]: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：未知 slot 或空目標回報於 `SlicedPartItem.error` 並回傳 `exit_code() == 1`。
- **階段決策紀錄**：`[P03:DR-01]` `OutlineOutput` 與 `SlicePartsOutput` 均已於 `sdk.py` 具備 `render_text()`，確保熱/冷 CLI 與 SDK 呈現一致。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-04 完整覆蓋 10 大語言全 L0 閉環與 `S01`/`S04` 契約。
- [x] **邊界防護**：EC-01 ~ EC-03 覆蓋 SPICE 續行／未閉合、切片缺槽與 `query_regions` 零後處理護欄。
- [x] **依賴純淨**：零硬編碼語言特判、`dev check ast` 0 FAIL / 0 WARN。
- **靈魂拷問與防護解法**：透過 `ctx.call` 委派 `parser_task` 與 `post_parse_tasks`，使內建格式與外部模組 100% 走同一條 IPC/執行期通道。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **微觀註解** | `custom_parsers.py`、`slicer.py` | Modify | 明確標註三護欄與 `SKELETON` 行號不變量 |

- **決策定稿**：**[P04:DR-01]** 確認 `sub_03` 規格定稿，立即進入實作。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `ast_engine/parsers/custom_parsers.py`（`html`/`css`/`spice` + `refine_markdown`）
- [x] **TASK-02**：實作 `ast_engine/slicer.py`（三維正交過濾大綱與 8-slot `SKELETON` 無損切片器）
- [x] **TASK-03**：擴充 `l0_service.py`、`contributes/ast.json` 與 `module_entry.py`（10 語言自注入 + `outline` + `slice`）
- [x] **TASK-04**：撰寫 `test_l0_custom_outline_slicer.py` 並通過 `dev check ast` 與 `/tmp` 自動化測試

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
