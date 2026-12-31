---
doc_type: "coding.reference"
status: "active"
source_paths:
  - "yscb/source/ast/sdk.py"
  - "yscb/source/ast/module_entry.py"
  - "yscb/source/ast/contributes/ast.json"
  - "yscb/source/ast/contributes/core.json"
  - "yscb/source/ast/configurable/config.project.json.tmpl"
  - "yscb/source/ast/manifest.json"
  - "yscb/source/ast/ast_engine/parsers/treesitter_driver.py"
  - "yscb/source/ast/ast_engine/parsers/regions.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./engine.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-30"
---

# `ast 2.0` 精確查表手冊 (`reference`)

本文件收錄 `ast 2.0` 全部 CLI 子命令旗標、符號選擇器文法、10 種內建語言規格、`.scm` Capture 契約、SDK 列舉／DTO／`TaskRef` 清冊，以及組態與擴充點結構。

---

## 1. CLI 13 子命令旗標矩陣

| 子命令 | 綁定 `TaskId` | 安全 / 派發 / 鎖 | 位置參數與選項（含短旗標與預設值） |
| :--- | :--- | :--- | :--- |
| `ast grep` | `ast.grep` | `SAFE` / `HYBRID` / 無 | `[patterns...]`；`-g/--grep`（可重複）、`-f/--files`、``--ftype``（無前導點）、`-s/--spaces`、`-i/--ignore-case`（`False`）、`--limit`（`0`＝4,000 字元自適應） |
| `ast outline` | `ast.outline` | `SAFE` / `HYBRID` / 無 | `<files...>`；`-v/--visibility`（`public\|non-private\|protected\|internal\|private`）、`-b/--binding`（`static\|non-static`）、`-k/--kind`（逗號分隔 `methods\|fields\|properties\|types`）、`-m/--merged`（`False`）、`--doc`/`--no-doc`（`True`） |
| `ast slice` | `ast.slice_parts` | `SAFE` / `HYBRID` / 無 | `<targets...>`；`-p/--part`（`outer\|signature\|doc\|body\|skeleton\|name\|parameters\|return_type`，預設 `outer`）、`--raw`（`False`） |
| `ast find` | `ast.query_nodes` | `SAFE` / `HYBRID` / 無 | `[query]`（預設 `""`）；`-f/--files`、`-s/--spaces`、`-l/--languages`、`-k/--kinds`、`--names`、`-v/--visibility`、`--orphans-only`（`False`）、`--include-exported-orphans`（`False`）、`--min-lines`（`0`）、`--include-markup`（`False`）、`--since-gen`（`None`）、`--sync`（`False`）、`--limit`（`50`）、`--offset`（`0`） |
| `ast callers` | `ast.callers` | `SAFE` / `HYBRID` / 無 | `<seeds...>`；`--depth`（`1`）、`--include-refs`（`False`）、`-s/--spaces`、`--sync`（`False`）、`--limit`（`50`） |
| `ast callees` | `ast.callees` | `SAFE` / `HYBRID` / 無 | `<seeds...>`；`--depth`（`1`）、`--expand-overrides`/`--no-expand-overrides`（`True`）、`-s/--spaces`、`--sync`（`False`）、`--limit`（`50`） |
| `ast impact` | `ast.impact` | `SAFE` / `HYBRID` / 無 | `<seeds...>`；`--depth`（`3`）、`--include-refs`（`False`）、`-s/--spaces`、`--sync`（`False`）、`--limit`（`50`） |
| `ast hierarchy` | `ast.hierarchy` | `SAFE` / `HYBRID` / 無 | `<seeds...>`；`-d/--direction`（`both\|in\|out`，預設 `both`）、`--depth`（`4`）、`-s/--spaces`、`--sync`（`False`）、`--limit`（`50`） |
| `ast refs` | `ast.refs` | `SAFE` / `HYBRID` / 無 | `<seeds...>`；`-s/--spaces`、`--sync`（`False`）、`--limit`（`50`） |
| `ast traverse` | `ast.traverse_edges` | `SAFE` / `HYBRID` / 無 | `<seeds...>`；`-d/--direction`（`in\|out\|both`，預設 `in`）、`-k/--edge-kinds`（預設 `calls,inherits,implements`）、`--depth`（`1`）、`-s/--spaces`、`--expand-overrides`/`--no-expand-overrides`（`True`）、`--status-filter`（`None`）、`--sync`（`False`）、`--limit`（`50`） |
| `ast status` | `ast.status` | `SAFE` / `HYBRID` / 無 | `-s/--spaces`（可選） |
| `ast sync` | `ast.sync` | `CONDITIONAL` / `HYBRID` / `ast:db` `PREEMPT` | `-s/--spaces`、`--rebuild`（`False`） |
| `ast clean` | `ast.clean` | `CONDITIONAL` / `COLD_ONLY` / `ast:db` `PREEMPT` | `-s/--spaces`（空值清全庫） |

> 內部非 CLI 任務：`ast.parse_files`、`ast.query_regions`、`ast.resolve`、`ast.catch_up_sync`（`ast:db` `SERIALIZE`）、`ast.bg_sync`（`DAEMON_ONLY` `PARALLEL`）、`ast.bg_sync_exec`（`DAEMON_ONLY` `ast:db` `SERIALIZE`）、`ast.health_check`（純唯讀無鎖 `core` `health_checks` 探針）、`ast.parse_html`、`ast.parse_css`、`ast.parse_spice`、`ast.refine_markdown`。

---

## 2. 符號選擇器文法與別名表

```ebnf
selector       := [ kind_alias SP ] [ file_prefix "::" ] qualified_name [ "(" param_list ")" ] [ "#" ordinal ]
file_prefix    := (* 含 "/", "\", "://" 或 "." 之相對路徑或語意 URI *)
qualified_name := (* 符號 FQN、C++ "::" 作用域路徑、短名或檔案路徑 *)
param_list     := param_type ( "," param_type )*   (* 支援巢狀 <...>, (...), [...], {...} *)
ordinal        := [1-9][0-9]*
```

**`kind_alias` 對應表（`sdk._KIND_ALIASES`，大小寫不敏感）**：

| 輸入別名 | 規範 `kind_filter` | 輸入別名 | 規範 `kind_filter` |
| :--- | :--- | :--- | :--- |
| `cls` / `class` | `class` | `prop` / `property` | `property` |
| `struct` | `struct` | `field` | `field` |
| `iface` / `interface` | `interface` | `const` / `constant` | `constant` |
| `enum` | `enum` | `var` / `variable` | `variable` |
| `type` / `type_alias` | `type_alias` | `event` | `event` |
| `fn` / `func` / `def` | `callable`（匹配 `function`/`method`/`constructor`） | `macro` | `macro` |
| `function` | `function` | `sec` / `section` | `section` |
| `meth` / `method` | `method` | `subckt` / `subcircuit` | `subcircuit` |
| `ctor` / `constructor` | `constructor` | `model` | `model` |

---

## 3. 內建 10 種語言規格矩陣（`contributes/ast.json`）

| `lang_id` | 副檔名 | 程式碼域 | 解析後端 / Grammar | 特殊宣告（Barrel / 接收者 / 折疊 / 精煉） |
| :--- | :--- | :--- | :--- | :--- |
| `python` | `.py`, `.pyi` | `true` | `tree_sitter_python` | Barrel `__init__.py`；`self`/`cls`、`super`；`__` private / `_` protected（保留 dunder public） |
| `csharp` | `.cs` | `true` | `tree_sitter_c_sharp` | `this`/`base`；`partial_modifier="partial"`；`file_scoped_namespace_declaration` EOF 容器 |
| `cpp` | `.cpp`, `.cc`, `.cxx`, `.hpp`, `.hh`, `.hxx`, `.h` | `true` | `tree_sitter_cpp` | 分隔符 `::`；`out_of_line_qualified_defs=true`；`access_specifier`；`this`；標頭／實作配對 |
| `c` | `.c` | `true` | `tree_sitter_c` | 標頭 `.h` ↔ 實作 `.c` 配對 |
| `typescript` | `.ts`, `.tsx` | `true` | `tree_sitter_typescript:language_typescript`（`.tsx` 覆寫 `language_tsx`） | Barrel `index.ts`/`index.tsx`；`this`/`super`；`#` private |
| `javascript` | `.js`, `.jsx`, `.mjs`, `.cjs` | `true` | `tree_sitter_javascript` | Barrel `index.js`/`index.mjs`；`this`/`super`；`#` private |
| `markdown` | `.md`, `.markdown` | `false` | `tree_sitter_markdown` + 行內 `inline_language` | 區塊＋行內 `.regions.scm`；`post_parse_tasks=["ast.refine_markdown"]` |
| `html` | `.html`, `.htm` | `false` | `parser_task: ast.parse_html` | 擷取標題、語意標籤與 ID 錨點 |
| `css` | `.css`, `.scss`, `.sass`, `.less` | `false` | `parser_task: ast.parse_css` | 擷取 class/id 選擇器、`@keyframes`、CSS/Sass/Less 變數 |
| `spice` | `.cir`, `.sp`, `.spice`, `.net`, `.cdl`, `.netlist` | `true` | `parser_task: ast.parse_spice` | 擷取 `.SUBCKT`/`.MODEL`、實例化 `CALLS` 邊與多行 `+` 續行 |

> 獨立環境依賴（`manifest.json`）：`venv_group: "ast"`，`pip_dependencies` 固定宣告 `tree-sitter>=0.23.0`、6 套主程式碼 Grammar（`>=0.23.0`）與 `tree-sitter-markdown>=0.3.0`。

---

## 4. `.scm` 與 `.regions.scm` Capture 契約

### 4.1 符號／邊查詢（`query_files` — `treesitter_driver.py`）

| Capture 名稱 | 語意與對應欄位 |
| :--- | :--- |
| `@definition.<kind>` | 宣告節點（`heading` 正規化為 `section`；`eof_container_nodes` 延伸至 EOF） |
| `@symbol.name` / `@symbol.header` / `@symbol.body` | 符號短名、簽名頭、主體區段（決定 `parts["signature"]` 與 `parts["body"]`） |
| `@symbol.parameters`（或 `@symbol.signature`）、`@symbol.return_type` | 參數列與回傳型別（預扣 `self_aliases` 計算 `arg_count`） |
| `@symbol.doc`（或 `@symbol.docstring`）、`@symbol.type_expr` | 文件註解與欄位／變數型別表達式（無內嵌 Docstring 時回退前導註解） |
| `@symbol.base` / `@reference.inherits`、`@symbol.implements` / `@reference.implements` | 建立 `INHERITS` / `IMPLEMENTS` 邊並填入 `TypeDetail.bases` |
| `@call.site` + `@call.target`（或 `@call.name`） | 建立 `CALLS` 邊並擷取單行 140 字元 `snippet` |
| `@import.stmt`、`@export.stmt` | 抽取 `ImportSpec` 與 `exported_names`（無 `@export.stmt` 時檢查 `__all__` 或頂層 `public`） |

### 4.2 無名區段查詢（`region_query_files` — `regions.py`）

| Capture / Predicate | 語意 |
| :--- | :--- |
| `@region.<kind>` | 建立 `SyntaxRegion(kind="<kind>", span=...)` |
| `@attr.<key>` | 將子節點去空白文字寫入 `attributes["<key>"]` |
| `@span.<key>` | 將子節點絕對位元組座標寫入 `<key>_start_byte` / `<key>_end_byte` |
| `#set! attr.<key> "<val>"` | 靜態常數屬性（同 Pattern 多區段時歸屬最小包覆區段） |

> 行內層（`LanguageSpec.inline`）僅掃描區塊 CST 之 `inline` 與 `pipe_table_cell` 宿主節點；Markdown 內建行內區段為 `code_span`、`link_destination`、`html_tag`。

---

## 5. `yscb.ast.sdk` 列舉、12 `TaskRef`、事件與主要 DTO

### 5.1 核心列舉與過濾型別

| 型別 | 成員值 |
| :--- | :--- |
| `SlicePartKind` | `outer`, `name`, `signature`, `parameters`, `return_type`, `doc`, `body`, `skeleton` |
| `EdgeKind` | `calls`, `imports`, `inherits`, `implements`, `references`, `declares`, `merges_with` |
| `ResolutionStatus` | `resolved`, `overload_group`, `ambiguous`, `external`, `unresolved`, `not_found` |
| `TraverseDirection` | `in`, `out`, `both` |
| `VisibilityFilter` | `"public"`, `"non-private"`, `"protected"`, `"internal"`, `"private"` |
| `BindingFilter` | `"static"`, `"non-static"` |
| `MemberCategoryFilter` | `"methods"`, `"fields"`, `"properties"`, `"types"` |
| `SymbolDetail` 聯合型別 | `CallableDetail`（`callable`）、`TypeDetail`（`type`）、`ValueDetail`（`value`）、`SectionDetail`（`section`） |

### 5.2 12 支公開 `TaskRef` 與領域事件

| `TaskRef` 常數 | `TaskId` | Input DTO → Output DTO |
| :--- | :--- | :--- |
| `AST_PARSE_FILES_REF` | `ast.parse_files` | `ParseFilesInput` → `ParseFilesOutput` |
| `AST_QUERY_REGIONS_REF` | `ast.query_regions` | `QueryRegionsInput` → `QueryRegionsOutput` |
| `AST_OUTLINE_REF` | `ast.outline` | `OutlineInput` → `OutlineOutput` |
| `AST_SLICE_PARTS_REF` | `ast.slice_parts` | `SlicePartsInput` → `SlicePartsOutput` |
| `AST_GREP_REF` | `ast.grep` | `GrepInput` → `GrepOutput` |
| `AST_STATUS_REF` | `ast.status` | `StatusInput` → `StatusOutput` |
| `AST_SYNC_REF` | `ast.sync` | `SyncInput` → `SyncOutput` |
| `AST_CATCH_UP_SYNC_REF` | `ast.catch_up_sync` | `SyncInput` → `SyncOutput` |
| `AST_CLEAN_REF` | `ast.clean` | `CleanInput` → `CleanOutput` |
| `AST_RESOLVE_REF` | `ast.resolve` | `ResolveInput` → `ResolveOutput` |
| `AST_QUERY_NODES_REF` | `ast.query_nodes` | `QueryNodesInput` → `QueryNodesOutput` |
| `AST_TRAVERSE_EDGES_REF` | `ast.traverse_edges` | `TraverseEdgesInput` → `TraverseEdgesOutput` |

- **領域事件 `AST_INDEX_UPDATED_EVENT`（`"ast.index_updated"`，`ordered=False`）**：載荷 `AstIndexUpdatedPayload(action: "synced"|"rebuilt"|"cleaned", ast_generation: int, space_generations: Mapping[str, int], updated_files: tuple[str, ...], deleted_files: tuple[str, ...], spaces_cleaned: tuple[str, ...])`。
- **同步輸出關鍵欄位（`SyncOutput`）**：`ast_generation`、`relink_mode`（`"noop"|"body_only"|"contract_relink"|"rebuild"`）、`parsed_files`、`deleted_files`、`rewritten_edge_files`、`total_symbols`、`total_edges`、`elapsed_ms`、`scanned_spaces: tuple[str, ...]`。

---

## 6. 組態 (`AstConfig`) 與擴充點 (`AST_EXTENSION_POINTS`)

### 6.1 `config://ast/config.project.json`

| 鍵名 | 型別 | 預設值 | 說明 |
| :--- | :--- | :--- | :--- |
| `default_spaces` | `tuple[str, ...]` | `()` | 無 `contributes` 宣告時之 L1 回退空間清單（零硬編碼） |
| `auto_sync_max_dirty_files` | `int` | `5` | L1 查詢前置透明自動追平之髒檔數上限 |
| `max_batch_size` | `int` | `256` | `ast.parse_files` / `ast.query_regions` / `ast.outline` / `ast.slice_parts` 單次批次上限 |
| `max_traverse_depth` | `int` | `16` | 圖譜 BFS 最大跳數上限 |
| `max_traverse_nodes` | `int` | `2000` | 圖譜單次遍歷回傳節點數上限 |

### 6.2 `contributes/ast.json` 雙扁平擴充點

- **`spaces`**（`tuple[str, ...]`，`EXTEND`）：欲納入 L1 符號圖譜與 `grep` 之 `core.space` ID（裸名自動正規化補前導 `/`）。
- **`languages`**（`dict[str, LanguageSpec]`，`MERGE`）：以 `lang_id` 為鍵宣告語言規格，支援巢狀欄位合併：
  - `extensions` / `spaces` / `query_files` / `region_query_files` / `barrel_filenames` / `post_parse_tasks`（`EXTEND`）
  - `grammar_by_extension`（`MERGE`）
  - `inline: InlineGrammarSpec`、`visibility_rules: VisibilityRulesSpec`、`scope_rules: ScopeRulesSpec`、`receiver_aliases: ReceiverAliasesSpec`、`symbol_folding: SymbolFoldingSpec`、`parser_task: Optional[TaskId]`
