---
doc_type: "coding.adr"
status: "active"
source_paths:
  - "yscb/source/ast/manifest.json"
  - "yscb/source/ast/sdk.py"
  - "yscb/source/ast/module_entry.py"
  - "yscb/source/ast/ast_engine/engine.py"
  - "yscb/source/ast/ast_engine/snapshot_ready.py"
  - "yscb/source/ast/ast_engine/clean_service.py"
  - "yscb/source/ast/ast_engine/sync_engine.py"
  - "yscb/source/ast/ast_engine/query_helpers.py"
  - "yscb/source/ast/ast_engine/store.py"
  - "yscb/source/ast/ast_engine/store_schema.py"
  - "yscb/source/ast/ast_engine/store_planner.py"
  - "yscb/source/ast/ast_engine/grammar_registry.py"
  - "yscb/source/ast/ast_engine/models.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./engine.md"
  - "./reference.md"
  - "../_project/OVERVIEW.md"
  - "../core/README.md"
last_updated: "2026-12-30"
---

# `ast 2.0` 設計備忘與防坑邊界 (`DESIGN_NOTES`)

本文件僅收錄 `ast 2.0` 中反直覺之工程取捨、隱藏不變量與高風險修改邊界。修改 `yscb/source/ast/` 任一核心路徑前必讀。

---

## `DN-01`：根目錄嚴禁 `__init__.py` 與 `ast/` 子目錄（標準庫防遮蔽）

> [!CAUTION]
> 嚴禁於 `yscb/source/ast/` 根目錄新增 `__init__.py` 或建立名為 `ast/` 的子目錄。

- **為何如此設計**：Tier 1 Worker 與測試沙盒會將模組根目錄加入 `sys.path`。一旦根目錄成為名為 `ast` 的套件或存在 `ast/` 子目錄，Python 直譯器與第三方套件（含測試框架）之 `import ast` 將被劫持，導致整個行程崩潰。
- **現行落地約束**：根目錄僅保留契約門面 `sdk.py`（由微內核掛載為 `yscb.ast.sdk`）與薄入口 `module_entry.py`；所有內部實作置於 `ast_engine/`，`ast_engine/models.py` 反向重匯出 `yscb.ast.sdk` 以維持跨層型別身分 100% 同一。`TestAstConstitutionalAudit` 對此執行靜態門禁。

---

## `DN-02`：隔離 Tree-sitter `.venv` 與零啟動原生載入

> [!CAUTION]
> 嚴禁於模組匯入期或 `AstModule.on_init` 預載 `tree_sitter` 原生 `.so`/`.dll`；外部擴充若新增 Tree-sitter 語言 wheel，必須宣告相同 `venv_group: "ast"`。

- **為何如此設計**：`ast` 依賴 `tree-sitter >= 0.23.0` 與 7 套預編譯語言 Grammar binary wheels，透過 `manifest.json` 宣告 `venv_group: "ast"` 隔離於獨立虛擬環境，避免污染 `core` 純標準庫基底與其他模組環境。
- **懶載與重用不變量**：
  - `GrammarRegistry.probe_grammars` 僅以 `importlib.util.find_spec` 檢查套件是否存在並快取結果，確保 `ast status` 與冷啟動零原生載入開銷。
  - `load_ts_language` 延遲匯入並透過 `inspect.getattr_static` 靜態解析入口函式（免觸發描述符副作用）；每個執行緒透過 `_ThreadParserStore` 重用 `ts.Parser`，已編譯 `ts.Query` 依 `(grammar_ref, blake2b_16)` 快取。
  - 已正式排除 `networkx` 與 `pickle`，圖譜計算完全由 Python 標準集合與 SQLite 索引承擔。

---

## `DN-03`：增量同步分流、`auto_sync_max_dirty_files` 三態追平與抗活鎖雙層背景同步

> [!CAUTION]
> 讀路徑前置追平必須呼叫 `AST_CATCH_UP_SYNC_REF`（`SERIALIZE`），嚴禁改回呼叫 `AST_SYNC_REF`（`PREEMPT`）；背景事件任務 `ast.bg_sync_exec` 必須維持 `skip_scan=True` 與 `SERIALIZE`。

- **三態追平與並發查詢防互搶**：
  - L1 查詢任務本身宣告 `lock=None`，避免持鎖重入（`ILLEGAL_LOCK_REENTRANCY`）。前置 `ensure_snapshot_ready` 依髒檔數分流：`1..auto_sync_max_dirty_files`（預設 `5`）或 `--sync` 時呼叫 `ast.catch_up_sync`（`SAFE` + `SERIALIZE`）排隊微秒追平；髒檔 `> 5` 且未帶 `--sync` 時直接零等待讀取既有 SQLite WAL 快照並標註 `is_stale=True`。
  - 若讀路徑呼叫 `PREEMPT` 寫鎖，多個並發查詢會彼此搶占取消；採 `SERIALIZE` 後同儕查詢可共享第一次追平成果，而前景顯式 `ast.sync`（`PREEMPT`）若搶占之，查詢端攔截 `TASK_PREEMPTED` 優雅降級回陳舊快照。
- **雙層背景同步防活鎖與因果迴圈**：
  - `ast.bg_sync`（`DAEMON_ONLY`、`lock=None`、`PARALLEL`）先無鎖過濾非納管空間事件（如未追蹤空間寫檔不碰 `ast:db`），僅納管空間再委派 `ast.bg_sync_exec`（`lock="ast:db"`、`SERIALIZE`、`skip_scan=True`）。
  - 若於背景事件鏈內執行 `ctx.spaces.scan`，會再次觸發 `SPACE_UPDATED_EVENT` 造成無限事件迴圈；故 `skip_scan=True` 為不可破壞之不變量。
- **數學等價兩段式重連與非程式碼快路徑**：
  - 淘汰易遺漏「斷鏈癒合（`UNRESOLVED -> RESOLVED`）」與「歧義解除（`AMBIGUOUS -> RESOLVED`）」之局部反向閉包猜測：僅於零增刪檔且全部修改檔 `decl_sig_hash` 不變時走 `body_only`（透過 `load_body_only_context` 零全表掃描）；契約變更則免重解析未改檔而於記憶體執行完整 4-Pass 並透過 `edge_fingerprint` 差量寫回。
  - 純非程式碼異動（如僅改 `.md` 且無 `imports` 與 `folded_groups` 關聯）走 `is_pure_non_code_delta` 局部引用者重連快路徑，避免改動文檔觸發全倉程式碼重連。

---

## `DN-04`：`ast find` 分頁前相關度排序與向上父容器折疊

> [!CAUTION]
> 當 `query` 非空時，不得將 `LIMIT / OFFSET` 下推至 SQL 取代 `rank_and_collapse_find_nodes`，否則同檔內大量同名子方法會擠爆分頁預算並淹沒頂層類別定義。

- **為何如此設計**：在大型倉儲搜尋類別或模組關鍵字（如 `Store` 或 `Sync`）時，類別本體與其下數十個子方法常同時命中子字串。若直接按檔名與行號分頁，高信噪比的精確匹配類別會被排在頁尾。
- **現行折疊與停用邊界（`query_helpers.py`）**：
  - 僅折疊「自身沒有已命中子孫、且其 `parent_id` 亦在本次命中集合內」之葉節點，將統計摘要附註於父節點右側（如 `(+3 methods, 1 field)`）。
  - 排序權重嚴格為：**精確名稱 > 前綴 > 子字串**，同層內**頂層容器（`class`/`interface`/`struct`/`enum`/`type_alias`/`function` 等）優先於成員**。
  - 當查詢含 `.` / `::`（明確鎖定成員路徑）或 `-k` 僅指定成員類型（`method`/`field`/`property`/`constant`/`enum_member`）時，自動關閉折疊以展開細項。

---

## `DN-05`：`ast refs` 查詢期補掃 `import_bindings` 與 `ValueDetail.type_expr`

> [!CAUTION]
> 不可僅依賴 `edges` 表作為 `ast refs` 唯一來源，亦不應將所有變數／欄位型別標註全數複製為持久化 `edges` 列。

- **為何如此設計**：型別註記（如欄位 `store: AstStore` 或 DTO 欄位型別）在多語言中數量極大且缺乏呼叫點語意；若全數物化為 `edges` 會顯著膨脹資料庫與連結耗時，但若完全忽略，刪改或重命名型別前 `ast refs` 將漏報純型別引用。
- **現行折衷實作（`query_helpers.py`）**：當 `traverse_edges` 以 `direction in (IN, BOTH)` 且 `status_filter is None` 查詢包含 `IMPORTS` 或 `REFERENCES` 邊種（即 `ast refs` 預設配置）時，於快照讀取期執行 `query_import_and_type_refs`：
  1. 掃描 `import_bindings.target_ids_json` 補齊符號級顯式 `IMPORTS` 邊；
  2. 對型別類種子（`len(name) >= 2`）以 `detail_json LIKE '%"type_expr"%'` 搭配詞界正則 `\b<name>\b` 補齊欄位／變數之型別 `REFERENCES` 邊（`snippet="type: <type_expr>"`）。

---

## `DN-06`：`ast.clean` 降級為 `CONDITIONAL` 但強制維持 `COLD_ONLY` 生命週期

> [!CAUTION]
> 嚴禁將 `ast.clean` 的 `dispatch_mode` 改為 `HYBRID` 或在刪檔前略過 `self._store.close()`。

- **為何如此設計**：
  - **權限降級為 `CONDITIONAL`**：AST 索引屬可完全再生之衍生快取，經由授權流程或工具維護清理不構成不可逆資料損失，故定位為 `CONDITIONAL`（仍須滿足任務授權條件）。
  - **強制 `COLD_ONLY` 與顯式關庫**：SQLite WAL 模式在常駐 Daemon 行程內持有 `index.db`、`index.db-wal`、`index.db-shm` 檔案句柄；若於 Daemon 熱執行刪庫，Windows 環境會立即觸發檔鎖錯誤或留下殘破 WAL 側檔。`COLD_ONLY` 確保由短命冷行程隔離執行，且全庫清除前顯式呼叫 `store.close()` 再依序刪除主檔與 `-wal`/`-shm` 並重設空間游標。
  - **按空間清理之 M:N 保護**：帶 `-s <space>` 時僅刪除 `file_spaces` 歸屬列，並僅實體清除剩餘歸屬數為 `0` 之孤兒檔案，防止跨多空間共享之檔案遭連坐刪除。

---

## `DN-07`：`Span` 尾端換行收斂與 L0 獨占 `parts`／`skeleton` 行號還原

> [!CAUTION]
> 凡將 Tree-sitter `(row, col)` 轉為 `Span`，必經 `make_span_from_points` 收斂尾端換行；不得將 `SymbolNode.parts` 寫入 L1 SQLite。

- **尾端換行收斂（`ast_engine/models.py`）**：Tree-sitter 對含尾端 `\n`（或 `\r\n`）之節點常回報 `end_point` 落於下一行 `column == 0`，若直接 `+1` 會使 `end_line` 與 `line_count` 虛增一行。`make_span_from_points` 統一將其收斂回前一行尾，保證與編輯器行號及 `slice` 標尺 100% 吻合。
- **L0 獨占切片與 `skeleton` 真實行號（`slicer.py`）**：`parts` 槽位座標對 L1 圖譜查詢無意義且佔用大量儲存，故僅於 L0 `include_parts=True` 即時計算；`slice -p skeleton` 折疊子函式體為 `...` 時同步產出 `line_numbers` 元組，確保折疊跳躍後每一行仍顯示原檔真實 `1-based` 行號。

---

## `DN-08`：零內核語言特判平權與 `query_regions` 純淨護欄

> [!CAUTION]
> 嚴禁在 `ast_engine/` 新增任何 `if language == ...` 分支，亦嚴禁讓 `ast.query_regions` 觸發 `post_parse_tasks`。

- **為何如此設計**：所有語法差異必須收斂至 `LanguageSpec` 宣告欄位（`visibility_rules`、`scope_rules`、`receiver_aliases`、`symbol_folding`、`inline`、`parser_task`、`post_parse_tasks`），確保外部模組與內建 10 格式平權。`L0Service` 僅對三支內建 `parser_task` 與 `ast.refine_markdown` 做同行程直調最佳化（外部 `TaskId` 走相同 DTO 經 `ctx.call` 派發），契約語意完全等價。
- **`query_regions` 快路徑隔離**：下游如 `knowledge-db` 需高頻提取 Markdown 圍欄代碼塊、連結目標或 Frontmatter，若 `query_regions` 觸發符號樹建構或 `post_parse_tasks` 將導致無謂解析與循環耦合，故在 `L0Service.query_regions` 中硬性隔離。

---

## `DN-09`：`SyncOutput.scanned_spaces` 精確鍵去重與事件零空轉契約

> [!CAUTION]
> `SyncOutput.scanned_spaces` 僅得收錄本次 `sync_index` 中實際成功執行 `ctx.spaces.scan(sp_id)` 之正規化精確空間鍵；嚴禁填入未掃描、掃描失敗或透過 `skip_scan=True` 略過之空間，亦嚴禁於 `relink_mode == "noop"` 時遞增 `ast_generation` 或發射 `AST_INDEX_UPDATED_EVENT`。

- **為何如此設計**：下游 `knowledge-db` 於 `sync_docs_workspace` 先呼叫 `AST_CATCH_UP_SYNC_REF`，隨後以精確成員測試 `sp.space_id not in ast_scanned_spaces` 決定是否跳過重複 `ctx.spaces.scan`。若 `ast` 誤將未掃描空間或非精確展開鍵混入 `scanned_spaces`，將導致下游漏掃異動文檔；反之若 `noop` 仍發射 `AST_INDEX_UPDATED_EVENT`，將觸發下游無效背景重算風暴。
