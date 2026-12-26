---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/ast/sdk.py"
  - "yscb/source/ast/module_entry.py"
  - "yscb/source/ast/contributes/ast.json"
  - "yscb/source/ast/ast_engine/grammar_registry.py"
  - "yscb/source/ast/ast_engine/l0_service.py"
  - "yscb/source/ast/ast_engine/slicer.py"
  - "yscb/source/ast/ast_engine/grep_service.py"
  - "yscb/source/ast/ast_engine/query_helpers.py"
  - "yscb/source/ast/ast_engine/engine.py"
  - "yscb/source/ast/ast_engine/store.py"
  - "yscb/source/ast/ast_engine/linker.py"
  - "yscb/source/ast/ast_engine/sync_engine.py"
  - "yscb/source/ast/ast_engine/selector.py"
  - "yscb/source/ast/ast_engine/hashing.py"
  - "yscb/source/ast/ast_engine/parsers/treesitter_driver.py"
  - "yscb/source/ast/ast_engine/parsers/regions.py"
  - "yscb/source/ast/ast_engine/parsers/custom_parsers.py"
related_docs:
  - "./README.md"
  - "./DESIGN_NOTES.md"
  - "../_project/OVERVIEW.md"
  - "../core/README.md"
last_updated: "2026-12-26"
---

# `ast 2.0` 引擎內部架構、連結管線與查詢語意

本手冊詳述 `ast 2.0` 的 L0 無狀態解析與區段提取、跨空間字面值直掃、L1 SQLite WAL 七表圖譜與 4-Pass 確定性連結器、全部查詢子命令語意，以及 `yscb.ast.sdk` 公開唯讀契約。

---

## 1. 執行分流與資料流總覽

```mermaid
flowchart TD
    REQ["CLI / SDK 請求"] --> SPLIT{"請求分層"}
    SPLIT -->|"outline / slice (含路徑) / parse_files / query_regions"| L0["L0Service (無鎖即時解析)"]
    SPLIT -->|"grep"| GREP["execute_space_grep (無鎖多字面值掃描)"]
    SPLIT -->|"find / resolve / traverse / callers / callees / impact / hierarchy / refs"| READY["_ensure_snapshot_ready (三態追平)"]
    SPLIT -->|"sync / bg_sync"| SYNC["sync_index (兩段式增量重連)"]

    L0 -->|"Tree-sitter"| TS["TreeSitterDriver + extract_regions_from_tree"]
    L0 -->|"parser_task"| CUSTOM["內建/外部自訂解析器 (HTML/CSS/SPICE/DSL)"]
    L0 -->|"post_parse_tasks"| POST["單檔語意精煉 (如 ast.refine_markdown)"]

    READY -->|"1..5 髒檔或 --sync"| CATCH["ast.catch_up_sync (SERIALIZE)"]
    READY -->|"0 髒檔或 >5 髒檔"| SNAP["SQLite WAL SnapshotReader (query_only=ON)"]
    CATCH --> SYNC
    SYNC --> DB["storage.local://ast/index.db (7 表 WAL)"]
    DB --> SNAP
```

---

## 2. L0 無狀態解析、方言系統與 Markdown 雙層區段

### 2.1 `GrammarRegistry` 與三軌平權擴充

`GrammarRegistry` 聚合 `AST_EXTENSION_POINTS`（`spaces` 與 `languages`），以副檔名與空間過濾器（`LanguageSpec.spaces`）分流，所有原生 `.so`/`.dll` 載入延遲至首次解析（`probe_grammars` 僅以 `importlib.util.find_spec` 探測）。三種正交擴充軌對內建與外部模組完全一致：

| 擴充軌 | 宣告欄位 | 內建自我注入範例 | 執行特徵 |
| :--- | :--- | :--- | :--- |
| **Tree-sitter 宣告軌** | `grammar`、`grammar_by_extension`、`query_files`、`region_query_files`、`inline` | `python`、`csharp`、`cpp`、`c`、`typescript`（`.tsx` 覆寫）、`javascript`、`markdown` | 透過 `inspect.getattr_static` 解析 `<pkg>[:<entry_fn>]`，重用執行緒區域 `Parser` 與 `(grammar_ref, blake2b_16)` 編譯快取 |
| **自訂主解析軌** | `parser_task`（`CustomParseInput` → `ParseFilesOutput`） | `html`（`ast.parse_html`）、`css`（`ast.parse_css`）、`spice`（`ast.parse_spice`） | 批次解析非 Tree-sitter 格式；`L0Service` 對三支內建任務直調，外部 `TaskId` 經 `ctx.call` 派發 |
| **單檔後處理疊加軌** | `post_parse_tasks`（`PostParseRefineInput` → `ParseFilesOutput`） | `markdown`（`ast.refine_markdown`） | 僅於建構 `FileSymbolGraph` 時按序批次執行；完成後由 `L0Service` 重新密封計算 `decl_sig_hash`；**`ast.query_regions` 嚴格跳過** |

### 2.2 L0 雙原語與單檔三顆正交雜湊

- **`SymbolNode`（具名語意符號）**：採最小通用骨架配對角色化 `SymbolDetail`（`CallableDetail`、`TypeDetail`、`ValueDetail`、`SectionDetail`），具對行號位移免疫之規範 ID `{file_path}::{fqn}[({norm_param_types})][#{dup_ordinal}]`。物理切片槽位 `parts` 僅於 `include_parts=True` 時填充，不落庫 L1。
- **`SyntaxRegion`（無名 CST 區段）**：由 `*.regions.scm` 通用驅動，不進入 L1 符號表。支援四項 Capture 約定：
  - `@region.<kind>`：建立 `SyntaxRegion(kind="<kind>", span=...)`。
  - `@attr.<key>`：寫入子節點去空白文字至 `attributes["<key>"]`。
  - `@span.<key>`：寫入子節點絕對位元組座標至 `<key>_start_byte` / `<key>_end_byte`。
  - `#set! attr.<key> "<val>"`：寫入靜態常數屬性（多區段同 Pattern 時歸屬最小包覆區段）。
  - 單檔結果按 `(start_byte, -end_byte, kind)` 排序並以單趟堆疊回填直接外層 `parent_index`。`L0Service` 內建上限 `512` 筆之 FIFO 區段快取（鍵為 `(lang_id, content_hash, kinds)`）。
- **單檔三顆正交雜湊（`hashing.py`）**：
  - `content_hash`：原始 UTF-8 `bytes` 之 SHA-256。
  - `decl_sig_hash`：僅涵蓋 `imports`、`is_barrel`、`exported_names` 與符號宣告樹骨架（排除函式體、註解、Docstring 與行號），於 `post_parse_tasks` 後密封，作為 `body_only` 與 `contract_relink` 分流依據。
  - `semantic_hash`：透過單趟 `CstTokenStream` 剔除註解、Docstring 與純空白後，以 `bisect` 對各符號區段切片計算 SHA-256。

### 2.3 Markdown 雙層區段擷取與引用精煉

1. **區塊層（`markdown.regions.scm`）**：使用 `tree_sitter_markdown` 擷取 `frontmatter`（`minus_metadata`）、`fenced_code_block`（含 `@attr.info_string` 與 `@span.content`）、`task_checkbox`（以 `#set! attr.state` 區分 `" "` / `"x"`）、`list_item`、`table`、`table_row` 與 `html_block`。
2. **行內層（`markdown.inline.regions.scm`）**：針對區塊 CST 中之 `inline` 與 `pipe_table_cell` 宿主節點，先執行快速位元組預篩（檢查 `` ` ``、`<`、`]`+`(`），命中時再以 `tree_sitter_markdown:inline_language` 解析並換算絕對位元組與行號，產出 `code_span`、`link_destination`、`html_tag`，並與區塊層合併回填 `parent_index`。
3. **後處理 `ast.refine_markdown`（`custom_parsers.py`）**：僅於 `parse_files` 路徑執行——跳過圍欄代碼塊與行內反引號內假連結，將相對 Markdown 連結與含 `.`／`_`／駝峰之反引號符號轉為歸屬最近章節之 `EdgeKind.REFERENCES` 邊；對無標題文件補建 `doc_section` 兜底節點。

---

## 3. L1 SQLite WAL 七表儲存與 4-Pass 確定性連結器

### 3.1 `storage.local://ast/index.db` Schema（`v1`–`v4` 遷移）

`AstStore` 透過 `env.open_database("index.db", migrations=AST_SCHEMA_MIGRATIONS)` 懶開啟 SQLite WAL 資料庫（啟用 `foreign_keys=ON` 與 Core 內建 `_yscb_generation` / `_yscb_watermarks` 系統表），共維護 **7 張實體表**：

| 表名 | 引入遷移 | 鍵值與職責定位 |
| :--- | :--- | :--- |
| `files` | `v1` | 主鍵 `file_path`；記錄 `space_key`、`language`、`is_code_domain`、三顆雜湊、`is_barrel`、`exported_json`、`raw_imports_json`、`file_gen` |
| `symbols` | `v1` | 主鍵 `symbol_id`（`ON DELETE CASCADE`）；含 `file` 虛擬根節點 `{file_path}::__file__`、階層 `parent_id`、`fqn`、`kind`、`visibility`、`is_exported`、`is_partial`、座標與 `detail_json`（不含 L0 `parts`） |
| `folded_groups` | `v1` | `WITHOUT ROWID` 複合鍵 `(group_key, symbol_id)`；記錄 `partial:<lang>::<fqn>` 與 `pair:<dir>/<stem>::<fqn>` 同體折疊群組與 `is_primary` |
| `import_bindings` | `v1` | 複合鍵 `(source_file, local_alias)`；持久化 Pass 2 消歧後之 `target_file`、`target_ids_json`、`is_wildcard`、`is_reexport` 與 `resolution_status` |
| `edges` | `v1` | 唯一鍵 `(source_file, is_synthetic, edge_ord, target_ord)`；同時承載 L0 原邊（`is_synthetic=0`）與連結合成邊（`is_synthetic=1`），以 `target_ord` 展開 `OVERLOAD_GROUP` 多目標 |
| `file_spaces` | `v2` | `WITHOUT ROWID` `(file_path, space_key)` M:N 空間歸屬表，支援 `/name` 聯合空間與單檔跨多空間註冊，避免單空間清庫誤刪共屬檔案 |
| `ast_meta` | `v2` | `WITHOUT ROWID` `(key, value)`；儲存 `ast_config_hash`（偵測組態漂移自動重建）與世代鍵控 `ast_stats_cache`（支撐 $O(1)$ `ast.status`） |

> [!NOTE]
> `v3` 補建 `idx_folded_file` 與 `idx_sym_file_byte` 覆蓋索引；`v4` 移除冗餘邊表索引並將 `idx_edges_out` 改為部分索引（`WHERE target_id IS NOT NULL`）以縮減寫入放大。所有 SQL `IN (...)` 查詢透過 `iter_chunks` 以 `SQLITE_IN_CHUNK_SIZE = 500` 分塊，防止觸及 SQLite 999 綁定參數上限。

### 3.2 4-Pass 確定性連結流水線（`linker.py`）

全倉連結於記憶體索引 `_WorkspaceIndex` 內執行，全程零啟發式猜測與零語言特判：

1. **Pass 1（`_pass1_folding` — 跨檔同體折疊）**：
   - **分部型別**：依 `LanguageSpec.symbol_folding.partial_modifier` 將同語言同 `fqn` 分部型別收編至 `partial:<lang>::<fqn>`（子成員最多者、平手取 `file_path` 字典序最小者為 `is_primary=1`），雙向寫入合成 `MERGES_WITH` 邊。
   - **標頭／實作配對**：依 `header_extensions` ↔ `impl_extensions`、同檔幹（stem）、同 `fqn`、相容 `arg_count` 與目錄鄰近度（同目錄 rank 0 或 `include`/`src` 鏡像 rank 1+）配對，寫入 `pair:...` 群組與 `DECLARES` 邊。
2. **Pass 2（`_pass2_imports` — 匯入消歧與多跳 Barrel 定點展開）**：
   - 依全部已註冊副檔名與 `barrel_filenames` 解析相對路徑、點號模組路徑與 C/C++ `#include`；非相對匯入未命中工作區標 `EXTERNAL`，相對匯入或檔內查無目標符號標 `UNRESOLVED`，同時寫入檔案級 `IMPORTS` 邊（`{src}::__file__ -> {tgt}::__file__`）。
   - 對 `is_barrel=1` 或具 `reexport` 標記之匯入樞紐執行最多 `_MAX_BARREL_ROUNDS = 8` 輪防環定點收斂，展開多跳 `export *` 與轉匯出綁定。
3. **Pass 3（`_pass3_type_dag_and_fields` — 繼承表與欄位型別表）**：
   - 合併分部型別所有 `partial_peers` 之基類宣告，保留宣告順序建立 `direct_bases`，並由 `_TypeHierarchyContext.mro_ancestors` 提供防環、記憶化之左優先 BFS MRO；同步解析 `ValueDetail.type_expr` 建立 `(type_id, field_name) -> target_type_id`。
4. **Pass 4（`_resolve_single_edge` — 四階作用域瀑布消歧）**：
   - 依序查驗：**顯式接收者**（`self_aliases` 含 `self.field.m` 二跳欄位型別派發與 `super_aliases` 嚴格查祖先）→ **同檔詞法作用域與包圍型別隱式成員** → **Pass 2 `import_bindings` 與預索引萬用字元匯入**（若匯入為 `EXTERNAL` 則呼叫邊同步標 `EXTERNAL`）→ **跨檔路徑／`#Symbol` 錨點或全倉唯一 FQN／短名匹配**。
   - 跨不同容器出現 2 個以上候選一律標 `AMBIGUOUS`；同容器可呼叫多載群比對已預扣接收者之整數 `arg_count`：唯一吻合升格 `RESOLVED`，多筆吻合展開為 `OVERLOAD_GROUP`。

### 3.3 增量同步四模式與事件零空轉守衛（`sync_engine.py`）

| 模式 (`relink_mode`) | 觸發條件 | 核心策略 |
| :--- | :--- | :--- |
| **`noop`** | 非重建且經副檔名白名單過濾後零增刪改檔 | 確認空間游標、回傳快取統計，**不遞增 `ast_generation` 且不發射事件** |
| **`body_only`** | 零增刪檔且全部異動檔 `decl_sig_hash` 未變 | 僅更新異動檔符號（保留 `folded_groups`），以 `load_body_only_context` 局部載入鄰居上下文執行 `run_body_only_link`、差量寫回邊表並 $O(1)$ 更新 `ast_stats_cache` |
| **`contract_relink`**（含非程式碼快路徑） | 有增刪檔或任一 `decl_sig_hash` 變更 | 若 `is_pure_non_code_delta` 為真（純文檔異動且無 `imports`/`folded_groups`），僅重連受波及引用者；否則僅解析異動檔，自 SQLite 投影未改檔執行完整 4-Pass 並依 SHA-256 `edge_fingerprint` 差量寫回（與 `--rebuild` 數學等價） |
| **`rebuild`** | `--rebuild`、冷庫（`ast_generation == 0` 或無水位）或 `ast_config_hash` 漂移 | 全空間列舉解析並重寫全部表與統計快取 |

> [!TIP]
> 併發鎖分層：`ast.sync` 與 `ast.clean`（`COLD_ONLY`）持 `ast:db` `PREEMPT`；讀路徑追平 `ast.catch_up_sync` 與背景執行 `ast.bg_sync_exec` 持 `ast:db` `SERIALIZE`；背景入口 `ast.bg_sync` 與全數 L0 / L1 查詢皆為 `lock=None` 零鎖設計。`SyncOutput.scanned_spaces` 回報本次 `sync_index` 實際成功執行 `ctx.spaces.scan` 的空間 ID 集合（`skip_scan=True` 或掃描失敗之空間不納入），供下游模組（如 `knowledge-db`）在精確鍵相符時避免重複掃描。

---

## 4. 查詢、讀碼與拓撲子命令語意契約

### 4.1 跨空間多字面值直掃：`grep`（`grep_service.py`）

- **零鎖多模式直掃**：不讀 L1 DB，直接呼叫 `ctx.spaces.scan` + `list_files` 遍歷所有納管空間（支援 `-s`、`-f` 路徑子字串、`--ftype` 副檔名、`-i` 忽略大小寫），單次請求同時掃描位置參數與 `-g` 全部字面值。
- **效能與安全護欄**：跳過空檔、超過 `1 MiB`（`_MAX_GREP_FILE_BYTES = 1_048_576`）之檔案，以及前 `4096` bytes 含空字節（`b"\x00"`）之二進位檔。
- **自適應輸出折疊**：結果按命中次數降冪排列；每檔最多附 8 個行號（`_MAX_GREP_LINES_PER_FILE`）與 100 字元單行樣本；`--limit 0`（預設）以總預算 `4,000` 字元（單模式保底 `1,200` 字元）截斷並提示剩餘檔數；0 命中且疑似正規表示式時附註純字面值提示。

### 4.2 結構化符號檢索：`find`（`engine.py`、`query_helpers.py`）

- **正交篩選**：預設排除 `file` 虛擬節點與非程式碼網域（加 `--include-markup` 納入）；支援選配 `names` 精確符號名 SQL `s.name IN (...)` 下推（與大量 `files` 併存時自動笛卡爾分塊防超 999 參數上限）；`-f` 先做精確路徑匹配，未命中再退回大小寫不敏感子字串匹配並於 0 命中時附 `[WARNING]`；支援 `--orphans-only`（`NOT EXISTS` 非自呼叫外部程式碼入邊，預設排除 `is_exported=1`，可加 `--include-exported-orphans`）、`--min-lines` 與 `--since-gen`。
- **分頁前相關度排序與向上折疊**：當 `query` 非空時，先經 `rank_and_collapse_find_nodes` 排序（精確 > 前綴 > 子字串；頂層容器 > 成員）並將父容器已命中的葉子成員折疊回父節點 `collapsed_notes`（如 `(+3 methods)`），避免成員洗版。若 `query` 含 `.` / `::` 或 `-k` 僅篩選成員類型，自動關閉折疊。渲染受 `8,000` 字元預算（保底 10 筆）控管並附 `Top files by hits`。

### 4.3 無鎖大綱與無損部位切片：`outline` 與 `slice`（`slicer.py`、`l0_service.py`）

- **`outline`**：
  - 預設 `merged=False` 走純 L0；支援 `-v`（`public`/`non-private`/`protected`/`internal`/`private`）、`-b`（`static`/`non-static`）、`-k`（逗號分隔 `methods|fields|properties|types`）與 `--no-doc`。
  - `index.db` 已存在時零鎖補註 `[Partial Siblings: ...]`；帶 `-m/--merged` 時先對原檔無過濾收集所有跨檔分部兄弟檔，再合併成員並套用 `-v/-b/-k` 篩選（確保分部容器不被提前濾除）。
  - 超過 `150L` 標註 `large: slice`；渲染超過 `8,000` 字元時自動執行三級無損壓縮：完整視圖（純葉欄位同行合併）→ 省略 `doc:` 摘要 → 折疊葉方法簽名為 `methods: fn(L1-5), ...`。
- **`slice`（`ast.slice_parts`）**：
  - 帶檔案前綴（`<path>::<fqn>`）100% 純 L0 即時切片；裸選擇器先經 L1 `ast.resolve` 批次定位（遇 `AMBIGUOUS` 列出至多 15 筆候選並回傳 `exit_code=1`），再單次批次 L0 切片（同檔僅解析一次）。
  - 支援 8 槽位（`SlicePartKind`）：`outer`、`name`、`signature`、`parameters`、`return_type`、`doc`、`body`、`skeleton`（折疊子函式體為 `...`、保留 Docstring，並藉 `line_numbers` 還原原檔真實 `1-based` 行號）。
  - **未命中迷你大綱（`suggest_similar_symbols`）**：若查詢含 `.`（如 `Cls.missing`），輸出該容器行號範圍與直屬 `methods:` / `members:` 迷你大綱（1,400 字元預算）及同檔同名提示；否則以 `difflib.get_close_matches` 搭配子字串與頂層符號列舉候選。

### 4.4 有向圖遍歷與 5 支語意門面：`traverse` / `callers` / `callees` / `impact` / `hierarchy` / `refs`

- **逐跳分塊 BFS（`_traverse_edges_from_snapshot`）**：依 `direction`（`in` / `out` / `both`）與 `edge_kinds` 在 SQLite `edges` 上進行有界逐跳 BFS（上限受 `AstConfig.max_traverse_depth=16`、`max_traverse_nodes=2000` 保護），另單獨保留直接遞迴自呼叫邊（`source_id == target_id`）。
- **5 支薄門面預設配置（`module_entry.py`）**：
  - `callers`：`IN`、`depth=1`、`CALLS`（`--include-refs` 加 `REFERENCES`）。
  - `callees`：`OUT`、`depth=1`、`CALLS`、`expand_overrides=True`（`_expand_polymorphic_overrides` 對抽象／介面方法沿 `INHERITS`/`IMPLEMENTS` 與分部群組向下展開具象同簽名覆寫實作）。
  - `impact`：`IN`、`depth=3`、`CALLS`/`INHERITS`/`IMPLEMENTS`（`--include-refs` 加 `REFERENCES`）。
  - `hierarchy`：`BOTH`、`depth=4`、`INHERITS`/`IMPLEMENTS`/`MERGES_WITH`/`DECLARES`。
  - `refs`：`IN`、`depth=1`、`CALLS`/`INHERITS`/`IMPLEMENTS`/`IMPORTS`/`REFERENCES`；透過 `query_import_and_type_refs` 額外補掃符號級 `import_bindings` 與型別種子之 `ValueDetail.type_expr` 詞界引用。
- **斷鏈審計（`--status-filter unresolved`）**：走專屬 SQL 下推路徑 `_query_unresolved_edges_for_seeds`，回報未解析呼叫／引用現場與行號。

---

## 5. `yscb.ast.sdk` 公開唯讀門面契約

`yscb/source/ast/sdk.py` 為全模組公開契約 SSOT（零 `Any`、零寫入原語）：

- **12 支正交 `TaskRef`**：
  - L0：`AST_PARSE_FILES_REF`、`AST_QUERY_REGIONS_REF`、`AST_OUTLINE_REF`、`AST_SLICE_PARTS_REF`。
  - 直掃：`AST_GREP_REF`。
  - L1 檢索與圖譜：`AST_RESOLVE_REF`、`AST_QUERY_NODES_REF`、`AST_TRAVERSE_EDGES_REF`。
  - L1 生命週期：`AST_STATUS_REF`、`AST_SYNC_REF`、`AST_CATCH_UP_SYNC_REF`、`AST_CLEAN_REF`。
  - （5 支 CLI 語意薄門面 `callers`/`callees`/`impact`/`hierarchy`/`refs` 定義於 `module_entry.py`，不於 `sdk.py` 重複匯出。）
- **統一 0-I/O 選擇器 `parse_selector`**：解析 `[kind ] [file_or_uri::]qualified_name[(param_types)][#ordinal]`，自動區分檔案前綴 `::`（含 `/`、`\`、`://` 或 `.`）與 C++ 作用域 `::`，並支援巢狀泛型括號參數切分；L1 解析由 `selector.py` 依「精確 `symbol_id` → 精確 `fqn` → 後綴／短名 → 裸檔案路徑 `__file__`」四階確定性消歧。
- **領域事件 `AST_INDEX_UPDATED_EVENT`（`"ast.index_updated"`）**：載荷 `AstIndexUpdatedPayload(action, ast_generation, space_generations, updated_files, deleted_files, spaces_cleaned)`，僅於 `ast_generation` 實質推進或 `ast.clean` 完成後發射，`noop` 零空轉。
