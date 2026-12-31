---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/ast/module_entry.py"
  - "yscb/source/ast/ast_engine/grammar_registry.py"
  - "yscb/source/ast/ast_engine/l0_service.py"
  - "yscb/source/ast/ast_engine/slicer.py"
  - "yscb/source/ast/ast_engine/grep_service.py"
  - "yscb/source/ast/ast_engine/query_helpers.py"
  - "yscb/source/ast/ast_engine/engine.py"
  - "yscb/source/ast/ast_engine/snapshot_ready.py"
  - "yscb/source/ast/ast_engine/find_query.py"
  - "yscb/source/ast/ast_engine/graph_traversal.py"
  - "yscb/source/ast/ast_engine/outline_merge.py"
  - "yscb/source/ast/ast_engine/clean_service.py"
  - "yscb/source/ast/ast_engine/store.py"
  - "yscb/source/ast/ast_engine/store_schema.py"
  - "yscb/source/ast/ast_engine/store_codec.py"
  - "yscb/source/ast/ast_engine/store_planner.py"
  - "yscb/source/ast/ast_engine/linker.py"
  - "yscb/source/ast/ast_engine/sync_engine.py"
  - "yscb/source/ast/ast_engine/selector.py"
  - "yscb/source/ast/ast_engine/hashing.py"
  - "yscb/source/ast/ast_engine/parsers/treesitter_driver.py"
  - "yscb/source/ast/ast_engine/parsers/regions.py"
  - "yscb/source/ast/ast_engine/parsers/custom_parsers.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
  - "../core/README.md"
last_updated: "2026-12-31"
---

# `ast 2.0` 引擎內部架構與管線設計 (`engine`)

本文件面向模組維護者，剖析 `ast 2.0` 之內部執行分流、L0 Tree-sitter 驅動與區段擷取管線、L1 SQLite WAL 七表儲存、4-Pass 確定性連結器、增量重連狀態機與查詢規劃器實作。對外行為規格見 [spec.md](./spec.md)，精確型別與旗標查表見 [reference.md](./reference.md)。

---

## 1. 執行分流與內部資料流

```mermaid
flowchart TD
    REQ["CLI / SDK 請求"] --> SPLIT{"請求分層"}
    SPLIT -->|"outline / slice (含路徑) / parse_files / query_regions"| L0["L0Service (無鎖即時解析)"]
    SPLIT -->|"grep"| GREP["execute_space_grep (無鎖多字面值直掃)"]
    SPLIT -->|"find / resolve / traverse / 5 支拓撲門面"| READY["ensure_snapshot_ready (三態追平)"]
    SPLIT -->|"sync / bg_sync"| SYNC["sync_index (兩段式增量重連)"]

    L0 -->|"Tree-sitter"| TS["TreeSitterDriver + extract_regions_from_tree"]
    L0 -->|"parser_task"| CUSTOM["自訂批次解析器 (HTML/CSS/SPICE/外部)"]
    L0 -->|"post_parse_tasks"| POST["單檔語意精煉 (如 ast.refine_markdown)"]

    READY -->|"1..5 髒檔或 --sync"| CATCH["ast.catch_up_sync (SERIALIZE)"]
    READY -->|"0 髒檔或 >5 髒檔"| SNAP["SQLite WAL SnapshotReader (query_only=ON)"]
    CATCH --> SYNC
    SYNC --> DB["storage.local://ast/index.db (7 表 WAL)"]
    DB --> SNAP
```

---

## 2. L0 解析管線、`GrammarRegistry` 與三顆正交雜湊

### 2.1 `GrammarRegistry` 與三軌平權分派

`GrammarRegistry`（`grammar_registry.py`）於 `AstModule.on_init` 聚合 `AST_EXTENSION_POINTS`（`spaces` 與 `languages`）但不預載任何原生二進位檔：

- **副檔名與空間解析優先序（`match_extension`）**：① 宣告了 `LanguageSpec.spaces` 且命中精確空間 ID → ② 命中 `/name` 聯合空間 → ③ 全域語言（`spaces=()`）。`extensions=()` 之純行內方言不進入副檔名表。
- **懶載與執行緒重用**：`probe_grammars` 僅以 `importlib.util.find_spec` 探測並快取；`load_ts_language` 延遲匯入並透過 `inspect.getattr_static` 解析 `<pkg>[:<entry_fn>]`；`_ThreadParserStore` 按執行緒重用 `ts.Parser`；已編譯 `ts.Query` 依 `(grammar_ref, blake2b_16)` 快取。
- **三軌執行路徑（`L0Service`）**：
  1. **Tree-sitter 宣告軌**：由 `TreeSitterDriver.parse_file` 單趟合併執行 `.scm` 與內建註解／字串 Span 查詢，收集符號、匯入、呼叫與引用，並透過 `_SpanLevelIndex` 以二分搜尋回填每個呼叫點之最近包圍符號 `source_id`。
  2. **自訂主解析軌（`parser_task`）**：內建 `ast.parse_html`、`ast.parse_css`、`ast.parse_spice` 同行程直調，外部 `TaskId` 經 `ctx.call` 批次派發。
  3. **單檔後處理軌（`post_parse_tasks`）**：於 `parse_files` 完成後按序批次執行（如 `ast.refine_markdown`）；完成後由 `_apply_post_parse_tasks` 重新計算並密封 `decl_sig_hash`。**`L0Service.query_regions` 嚴格跳過此階段**，並以無鎖 `dict` + `deque` 維護上限 `512` 筆之 FIFO 區段快取（鍵為 `(lang_id, grammar_ref, content_hash, kinds)`）。

### 2.2 雙層 `SyntaxRegion` 擷取與三顆雜湊

- **區塊＋行內雙層區段（`parsers/regions.py`）**：主層跑 `region_query_files`；若 `LanguageSpec.inline` 存在且命中需求區段類型，僅針對區塊 CST 內 `_INLINE_HOST_NODE_TYPES = {"inline", "pipe_table_cell"}` 執行快速位元組預篩（檢查 `` ` ``、`<`、`](`），命中再以行內 Grammar 解析並換算絕對位元組與 `(line, col)`，最後按 `(start_byte, -end_byte, kind)` 排序以單趟堆疊回填 `parent_index`。
- **三顆正交雜湊（`hashing.py`）**：
  - `content_hash`：原始 UTF-8 `bytes` SHA-256。
  - `decl_sig_hash`：僅涵蓋 `imports`、`is_barrel`、`exported_names` 與符號宣告樹骨架（排除函式體、註解、Docstring 與行號），決定 `body_only` 與 `contract_relink` 分流。
  - `semantic_hash`：由單趟 `CstTokenStream` 剝離註解、Python Docstring 與純空白後，以 `bisect` 對各符號位元組區段切片計算 SHA-256。

---

## 3. L1 SQLite WAL 七表架構（`store*.py` 四軸拆分）

儲存層按四個正交責任軸拆分：`store_schema.py`（DDL／`v1`–`v4` 遷移／分塊／二級索引）、`store_codec.py`（空間鍵述詞／JSON 編解碼／列投影）、`store_planner.py`（連結器 SQL 規劃與非程式碼增量查詢）與 `store.py`（`AstStore` 生命週期與資料表 CRUD 函式）。`AstStore` 透過 `env.open_database("index.db", migrations=AST_SCHEMA_MIGRATIONS)` 懶開啟 WAL 資料庫（啟用 `foreign_keys=ON`），共 7 張實體表與 15 支 `v4` 二級索引（全量重建時先 `drop_secondary_indexes` 再 `recreate_secondary_indexes`）：

| 表名 | 遷移 | 主鍵／唯一鍵與核心職責 |
| :--- | :--- | :--- |
| `files` | `v1` | PK `file_path`；存 `space_key`、`language`、`is_code_domain`、三顆雜湊、`is_barrel`、`exported_json`、`raw_imports_json`、`file_gen` |
| `symbols` | `v1` | PK `symbol_id`（`ON DELETE CASCADE`）；含 `{file_path}::__file__` 根節點、`parent_id`、`fqn`、`kind`、`visibility`、`is_exported`、`is_partial`、座標與 `detail_json`（不存 `parts`） |
| `folded_groups` | `v1` | `WITHOUT ROWID` PK `(group_key, symbol_id)`；存 `partial:<lang>::<fqn>` 與 `pair:<dir>/<stem>::<fqn>` 同體折疊與 `is_primary` |
| `import_bindings` | `v1` | PK `(source_file, local_alias)`；存 Pass 2 消歧後之 `target_file`、`target_ids_json`、`is_wildcard`、`is_reexport`、`resolution_status` |
| `edges` | `v1` | UNIQUE `(source_file, is_synthetic, edge_ord, target_ord)`；承載 L0 原邊（`0`）與連結合成邊（`1`），以 `target_ord` 展開多載目標 |
| `file_spaces` | `v2` | `WITHOUT ROWID` PK `(file_path, space_key)`；M:N 空間歸屬表，支撐 `/name` 聯合空間與按空間安全清庫 |
| `ast_meta` | `v2` | `WITHOUT ROWID` PK `key`；存 `ast_config_hash` 與世代鍵控 `ast_stats_cache`（支撐 $O(1)$ `ast.status`） |

> [!NOTE]
> `v3` 新增 `idx_folded_file` 與 `idx_sym_file_byte`；`v4` 刪除 3 支冗餘邊表索引並將 `idx_edges_out` 改為部分索引（`WHERE target_id IS NOT NULL`）降低寫入放大。所有 `IN (...)` 查詢透過 `iter_chunks` 以 `SQLITE_IN_CHUNK_SIZE = 500` 分塊。

---

## 4. 4-Pass 確定性連結器與增量同步狀態機

### 4.1 4-Pass 記憶體連結管線（`linker.py`）

全倉連結於 `_WorkspaceIndex` 內執行，零啟發式猜測與零語言特判：

1. **Pass 1（`_pass1_folding`）**：依 `partial_modifier` 折疊同語言同 `fqn` 分部型別（子成員最多、平手取 `file_path` 字典序最小為 `is_primary=1`，雙向合成 `MERGES_WITH` 邊）；依 `header_extensions`/`impl_extensions`、同檔幹、同 `fqn`、相容 `arg_count` 與目錄鄰近度配對標頭與實作（合成 `DECLARES` 邊）。
2. **Pass 2（`_pass2_imports`）**：依已註冊副檔名與 `barrel_filenames` 消歧相對匯入、點號模組與 `#include`（非相對未命中標 `EXTERNAL`，相對或檔內查無目標標 `UNRESOLVED`，同步寫入檔案級 `IMPORTS` 邊）；於最多 `_MAX_BARREL_ROUNDS = 8` 輪防環定點收斂內，同時展開 `is_barrel=1`／`reexport` 樞紐（含萬用字元轉匯出）與非 `__init__.py` 門面檔（如 `sdk.py`）之具名再匯出鏈（非 barrel 門面檔不外洩萬用字元綁定）。
3. **Pass 3（`_pass3_type_dag_and_fields`）**：合併 `partial_peers` 基類建立 `direct_bases`，以 `_TypeHierarchyContext.mro_ancestors` 提供防環記憶化左優先 BFS MRO；同步解析 `ValueDetail.type_expr` 建立 `(type_id, field_name) -> target_type_id`。
4. **Pass 4（`_resolve_single_edge`）**：四階瀑布消歧：① 顯式接收者（`self_aliases` 含 `self.field.m` 透過 `_lookup_field_type_ids` 沿 `mro_ancestors` 與 `partial_peers` 查找欄位型別再經 `_resolve_member_chain` 多段派發、`super_aliases` 嚴格查祖先）→ ② 同檔詞法作用域與包圍型別隱式成員 → ③ Pass 2 `import_bindings` 與萬用字元匯入 → ④ 跨檔路徑／`#Symbol` 錨點或全倉唯一 FQN／短名。跨容器 `>= 2` 候選標 `AMBIGUOUS`；同容器多載依已預扣接收者之 `arg_count` 升格 `RESOLVED` 或展開 `OVERLOAD_GROUP`。

### 4.2 增量同步四模式與鎖分層（`sync_engine.py`）

| 模式 (`relink_mode`) | 進入條件 | 內部行為 |
| :--- | :--- | :--- |
| **`noop`** | 非重建且經已註冊副檔名過濾後零增刪改檔 | 確認空間游標、回傳快取統計，**不遞增 `ast_generation` 且不發射事件** |
| **`body_only`** | 零增刪檔且全部異動檔 `decl_sig_hash` 不變 | 僅更新異動檔符號（保留 `folded_groups`），經 `load_body_only_context` 局部載入鄰居執行 `run_body_only_link`、差量寫回邊表並 $O(1)$ 更新 `ast_stats_cache` |
| **`contract_relink`** | 有增刪檔或任一 `decl_sig_hash` 變更 | 若 `is_pure_non_code_delta` 為真（純非程式碼異動且無 `imports`/`folded_groups`），僅重連受波及引用者；否則僅解析異動檔，自 SQLite 投影未改檔跑完整 4-Pass 並依 SHA-256 `edge_fingerprint` 差量寫回 |
| **`rebuild`** | `--rebuild`、冷庫或 `ast_config_hash` 漂移 | 全空間列舉解析，卸載並重建二級索引，重寫全部表與統計快取 |

- **併發鎖拓撲與空間快路徑**：`ast.sync` / `ast.clean`（`COLD_ONLY`）持 `ast:db` `PREEMPT`；`ast.catch_up_sync` / `ast.bg_sync_exec`（`skip_scan=True`）持 `ast:db` `SERIALIZE`；`ast.bg_sync`（`DAEMON_ONLY`、`PARALLEL`）與全部 L0 / L1 查詢及 `grep` 皆為 `lock=None`。`sync_index`、`snapshot_ready` 與 `execute_space_grep` 於多空間情境透過 `SpaceClient.{status_many,list_files_many,diff_many,scan_many}`（`list_files`/`list_files_many` 均帶 `include_hashes=False`，部分空間無權限／不存在時自動逐項降級）合併 IPC 往返，且增量 `SpaceDiffBatch` 透過 `SpaceClient.resolve_uris` 單次批次解析 URI 消除 N+1 IPC。

---

## 5. L1 查詢規劃器與加速路徑（`engine.py` 五軸拆分、`query_helpers.py`、`grep_service.py`）

`AstService`（`engine.py`）將 L1 執行責任拆分為五個正交模組：`snapshot_ready.py`（空間驗證與三態追平）、`find_query.py`（`find` SQL 規劃）、`graph_traversal.py`（BFS 圖走訪與多型展開）、`outline_merge.py`（`-m` 跨檔分部合併）與 `clean_service.py`（冷啟動清庫與空間游標重設）。

- **`query_nodes_from_snapshot`（`find_query.py`）**：`since_gen` 命中 `<= 500` 檔時改以 `IN (...)` 避免全表 JOIN；大清單 `files` 與 `names` 自動依 `SQLITE_IN_CHUNK_SIZE = 500` 做笛卡爾分塊查詢；`query` 非空時先全量抓取後經 `rank_and_collapse_find_nodes` 排序折疊再切分頁。
- **`traverse_edges_from_snapshot`（`graph_traversal.py`）**：採逐跳分塊 BFS（跳過 `visited` 並單獨保留直接遞迴自呼叫邊）；`expand_overrides=True` 時透過 `expand_polymorphic_overrides` 對抽象／介面方法沿 `INHERITS`/`IMPLEMENTS` 與分部群組向下展開具象實作；含 `IMPORTS`/`REFERENCES` 之入邊查詢額外呼叫 `query_import_and_type_refs` 補掃 `import_bindings` 與 `ValueDetail.type_expr`。
- **`execute_space_grep`（`grep_service.py`）**：以 `(space_id, rel)` 建鍵並依實體路徑去重，避免跨不同空間同名相對路徑遭靜默覆蓋；於全 ASCII 區分大小寫模式且檔案無特殊 Unicode 換行符（`\r\n`/`\n` 以外）時走純 `bytes` 掃描快路徑（`_scan_bytes_literal_hits`），免全檔 UTF-8 解碼與逐行分割。
