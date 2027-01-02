# 專題調研與分析報告：`ast` 模組全量唯讀程式碼與測試套件審計（Shard R08 / `Mode A`）

> **調研主題**：YS-Codebase 2.0 `yscb/source/ast/` 全量生產程式碼（`Mode A` `/code-audit`）與測試套件（`/test-audit`）深度靜態審計  
> **建立日期**：2027-01-02  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：本報告為全倉 `Mode A` 唯讀靜態品質審計之 **Shard R08（`yscb/source/ast/`）** 分片交付物，針對 Core 2.0 多語言零特權語法樹（L0 Tree-sitter 雙層解析／無損部位切片／`SyntaxRegion` 擷取）與確定性 SQLite WAL 符號圖譜引擎（L1 4-Pass 連結器／兩段式增量同步／多跳拓撲走訪／零鎖多字面量掃描）執行 100% 檔案覆蓋之 Micro + Meso + 跨模組契約邊界審計，並對 `tests/` 全部測試檔案建立 1:1 檔案與方法級收斂藍圖。
- **調研範疇與約束條件**：
  - **生產程式碼範疇（100% 覆蓋，共 30 支 `.py` 檔 + 6 支清單／貢獻／組態檔 + 13 支 `.scm` 查詢資產）**：
    1. 模組根入口與公開契約：`yscb/source/ast/module_entry.py`（`703L`）、`yscb/source/ast/sdk.py`（`1,557L`）、`yscb/source/ast/manifest.json`、`yscb/source/ast/configurable/config.project.json.tmpl`、`yscb/source/ast/contributes/{ast,core,agents-workflow,knowledge-db}.json`。
    2. L0／L1 核心引擎（`yscb/source/ast/ast_engine/` 共 23 支 `.py`）：`__init__.py`、`_prof.py`、`models.py`、`grammar_registry.py`、`hashing.py`、`l0_service.py`、`slicer.py`、`outline_merge.py`、`selector.py`、`find_query.py`、`query_helpers.py`、`graph_traversal.py`、`grep_service.py`、`link_types.py`、`linker.py`、`store_schema.py`、`store_codec.py`、`store.py`、`store_planner.py`、`snapshot_ready.py`、`sync_engine.py`、`clean_service.py`、`engine.py`。
    3. 解析驅動子套件（`yscb/source/ast/ast_engine/parsers/` 共 5 支 `.py`）：`__init__.py`、`treesitter_driver.py`、`regions.py`、`ts_helpers.py`、`custom_parsers.py`。
  - **測試程式碼範疇（100% 覆蓋，共 8 支 `.py` 檔）**：`yscb/source/ast/tests/` 下 `_ast_space_helper.py`、`test_sdk_and_registry.py`、`test_l0_treesitter_and_regions.py`、`test_l0_custom_outline_slicer.py`、`test_l1_linker.py`、`test_l1_store_and_sync.py`、`test_l1_queries_and_cli.py`、`test_e2e_scenarios_and_extensions.py`。
  - **生命週期模式與硬性紅線**：鎖定 **`[Mode A]`（允許破壞性清理與架構收斂）**；執行過程 100% 唯讀（零源碼／測試／帳本修改）。凡涉及 `D2` 刪碼、轉發殼拔除或 `yscb.ast.sdk` 契約收斂，均一律通過全倉 `python yscb.py ast refs` + `python yscb.py ast grep` 雙重驗證並詳列同步更新座標；嚴守反過度工程四守則與 `S6`「三不拆閘門（Three No-Split Gates）」。
  - **嚴重度與壞味道準則**：生產端依 `D1-D5` × `S1-S6` 判定 `[P0]`（正確性缺陷、快取／例外穿透危害、單檔混雜正交變更軸）、`[P1]`（殘留轉發匯出、雙軌快取與重複控制流骨架、`>3` 層深巢狀／超長多階段程序、`>6` 鬆散參數／無名 Tuple 資料團塊）、`[P2]`（魔法常數、分隔註解、文件版本微漂移）；測試端依 `[T-01]`–`[T-06]` 逐檔逐方法審查。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 巨觀隔離邊界、Meso 模組拓撲與「三不拆閘門」反證 (Macro & Meso Topology & No-Split Falsification)

#### 2.1.1 Tier-1 隔離、純 SDK 邊界與憲法級守則合規驗證（`D5` Pass 項）

經全量掃描 `yscb/source/ast/` 全部 30 支生產 `.py` 檔與清單資產，以下核心架構紅線驗證為 **100% 合規（Pass）**：

1. **純 SDK 匯入與零特權 I/O 邊界**：全模組 25 處 `from core.*` 匯入 100% 僅引用公開 `core.surface.sdk` 與 `core.surface.sdk.advanced`，**零**任何私有 `core.filesystem.*`、`core.storage.*`、`core.execution.*` 越界匯入；生產端 **零**直接匯入 `sqlite3`、`os`、裸 `open()` 或 `pathlib.Path` 宿主 I/O（檔案讀寫與刪除全數經由 `ctx.vfs` 與 `env.open_database` 代理，路徑運算純用 `PurePosixPath`）。
2. **零標準庫遮蔽與空間零侵入**：模組根目錄無 `__init__.py` 且無 `ast/` 子目錄（絕不劫持 Python 標準庫 `import ast`）；`manifest.json` 宣告 Tier-1 `venv_group: "ast"`、`eager_warmup: false`，僅釘選 `tree-sitter >=0.23.0` 與 7 套 Grammar wheels（零 `networkx`／`pickle`）；`contributes/core.json` 僅註冊唯讀健康檢查 `ast.health_check`（零侵入 `spaces`、`uri_schemes` 或 `gated_allow_rules`）；`on_init` 與 `GrammarRegistry.probe_grammars` 僅以 `importlib.util.find_spec` 探測而絕不在匯入期載入 `.so`/`.dll`。
3. **零硬編碼語言分支與四層鎖定拓撲**：`ast_engine/` 內零 `if language == ...` 硬編碼分支（全由 `LanguageSpec` 規則驅動）；L0／L1 查詢、`ast.grep` 與 `ast.bg_sync`（`DAEMON_ONLY` + `PARALLEL`）皆宣告 `lock=None`；`ast.sync` 與 `ast.clean`（`COLD_ONLY`，先呼叫 `store.close()` 釋放 Windows `-wal`/`-shm` 句柄）持 `ast:db` `PREEMPT`；`ast.catch_up_sync` 與 `ast.bg_sync_exec`（`skip_scan=True` 防事件死循環）持 `ast:db` `SERIALIZE`；SQL `IN (...)` 查詢均透過 `iter_chunks`（`SQLITE_IN_CHUNK_SIZE = 500`）分塊。
4. **跨模組下游公開契約盤點（`yscb.ast.sdk` 外部依賴面）**：
   - `knowledge-db` 依賴：`AST_INDEX_UPDATED_EVENT`、`AstIndexUpdatedPayload`、`AST_STATUS_REF`、`StatusInput`、`AST_CATCH_UP_SYNC_REF`、`SyncInput`、`SyncOutput.scanned_spaces`、`AST_PARSE_FILES_REF`、`ParseFilesInput`、`FileParseItem`、`AST_QUERY_NODES_REF`、`QueryNodesInput`（含 `names`/`since_gen`）、`AST_RESOLVE_REF`、`ResolveInput`、`AST_TRAVERSE_EDGES_REF`、`TraverseEdgesInput`、`TraverseDirection`、`EdgeKind`、`ResolutionStatus`、`SymbolNode`、`TypeDetail`。
   - `agents-workflow` 依賴：`AST_QUERY_REGIONS_REF`、`QueryRegionsInput`、`QueryRegionsOutput`、`FileRegionsResult`、`FileParseItem`、`SyntaxRegion`、`Span`（及內建 `markdown` 9 種 `SyntaxRegion.kind`）。

#### 2.1.2 Meso 套件內依賴拓撲與 `S6`「三不拆閘門」反證 (Devil's Advocate Falsification)

- **套件內靜態無環（零循環匯入／零函式內延遲模組匯入）**：`ast_engine/` 內無雙向循環匯入（僅 `grammar_registry.py:42, 248` 為守則強制之 `import tree_sitter as ts` 延遲原生擴充載入，屬合法設計）。**惟發現一處讀寫層反向耦合（詳見 `[P0-04]`）**：唯讀快照準備器 `snapshot_ready.py:16-20` 跨檔匯入重型寫入引擎 `sync_engine.py` 之 3 個私有符號（`_META_CONFIG_HASH_KEY`、`_read_space_dirty_counts`、`_space_watermark_key`），導致任何唯讀查詢冷啟動皆連帶載入 `sync_engine` → `linker` → `store_planner` 整條寫入鏈。
- **`S6`「三不拆閘門」反證（嚴禁按 LOC 強拆之高內聚模組）**：
  1. `ast_engine/linker.py`（`1,309L`）— **命中不拆閘門 #2（禁止拆檔）**：Pass 1–4 共享單一 `_WorkspaceIndex`、`syn_edges`、`bindings_by_file`、`partial_peers` 與 `_TypeHierarchyContext` 累加器，`run_body_only_link` 亦直接複用 Pass 1/3/4；強拆為多檔僅會暴露大量跨檔私有結構。應維持單檔，僅在內部執行 `S1`/`S4`/`S5` 階段與參數重構。
  2. `ast_engine/parsers/treesitter_driver.py`（`1,032L`）— **命中不拆閘門 #2（禁止拆檔）**：單檔 CST 擷取 → `_RawSymbol` 巢狀化 → `_freeze_symbol_list` → `_SpanLevelIndex` → `FileSymbolGraph` 為單一線性編譯管線。
  3. `ast_engine/grep_service.py`（`717L`）— **命中不拆閘門 #1/#2（禁止拆檔）**：`_GrepCacheState`、`GrepCache` 與 `execute_space_grep` 共用同一 VFS 世代快取狀態機，專屬服務 `ast.grep`。
  4. `ast_engine/store_planner.py`（`676L`）、`store.py`（`656L`）、`graph_traversal.py`（`632L`）— **禁止拆檔**：儲存層已按 DDL（`store_schema`）、編解碼（`store_codec`）、CRUD（`store`）、連結查詢規劃（`store_planner`）四條正交軸拆妥；`graph_traversal.py` 為單一唯讀 BFS 走訪引擎，僅需內部 `S1` 拆解 `307L` 巨型函式。
  5. `ast_engine/sync_engine.py` 之寫入主幹（`L393-1316`，`924L`）— **命中不拆閘門 #1/#2**：`ast:db` 寫鎖交易與四路重連分流（`body_only` / `non_code_fast` / `prelinked_rebuild` / `contract_relink`）高度內聚，**僅應抽離 `L128-390` 正交的零鎖唯讀狀態探針軸（`[P0-04]`）**，寫入管線本身維持單檔。

### 2.2 生產程式碼五維度靜態診斷總表（`D1-D5` × `S1-S6`）

| 編號 | 檔案與行號座標 | 維度 | 嚴重度 | 核心診斷摘要（Smell & Impact） | 重構定律 |
| :---: | :--- | :---: | :---: | :--- | :---: |
| `[P0-01]` | `yscb/source/ast/ast_engine/sync_engine.py:287-292, 362-374`<br>`yscb/source/ast/module_entry.py:306-317` | `D4` / `D1` | `[P0]` | `collect_status_stats` 以過濾後之 `target_spaces` 取代全量 `configured_spaces` 重算 `ast_config_hash`，於 `default_spaces` 多空間配置下執行 `ast status -s <subset>` 會誤判 `is_stale=True`、擊穿 O(1) 水位快路徑，且每次 `status` 重複計算兩次組態雜湊 | `S3`, `S5` |
| `[P0-02]` | `yscb/source/ast/ast_engine/l0_service.py:188-204, 397-422`<br>`yscb/source/ast/ast_engine/engine.py:56-59, 244-248`<br>`yscb/source/ast/ast_engine/grammar_registry.py:277-288, 314, 451`<br>`yscb/source/ast/ast_engine/hashing.py:121, 125` | `D4` | `[P0]` | (1) `L0Service._query_cache` 永久快取 `.scm` 文字且無任何釋放入口，`_region_cache` 鍵亦未納入 `.regions.scm` 雜湊，導致暖駐 Daemon 下修改 `.scm` 後執行 `ast sync --rebuild` 仍靜默套用舊查詢；(2) `get_compiled_query` / `run_query_matches` 未將 `ts.QueryError` 轉譯為 `YscbError`，語法錯誤之 `.scm` 會穿透 `L0Service` 批次防護直接崩潰，另兩處則誤用過寬之 `except Exception:` | `S3` |
| `[P0-03]` | `yscb/source/ast/sdk.py:1-1557`<br>`yscb/source/ast/ast_engine/selector.py:12`<br>`yscb/source/ast/ast_engine/slicer.py:25` | `D1` | `[P0]` | `sdk.py`（`1,557L`）單檔混載「跨模組公開資料契約／`TaskRef`」、「選擇器語法解析器」與「約 `640L` CLI 終端純文字排版與 8K/4K 預算摺疊器」三條正交變更軸，且迫使 `ast_engine` 跨邊界匯入私有 `_split_selector_params` | `S6` |
| `[P0-04]` | `yscb/source/ast/ast_engine/sync_engine.py:70-81, 128-390`<br>`yscb/source/ast/ast_engine/snapshot_ready.py:16-20`<br>`yscb/source/ast/ast_engine/clean_service.py:22-23, 81-83, 93` | `D1` / `D2` | `[P0]` | `sync_engine.py` 混載零鎖唯讀空間狀態／組態雜湊探針與持鎖寫入狀態機，迫使唯讀 `snapshot_ready.py` 反向匯入 `sync_engine` 3 個私有底線符號並拖入整條寫入／連結依賴圖，且致 `clean_service.py` 重複硬編碼 `_CONSUMER_ID` 與 `"space_gen:"` | `S6` |
| `[P1-01]` | `yscb/source/ast/sdk.py:34`<br>`yscb/source/ast/ast_engine/models.py:43, 215`<br>`yscb/source/ast/ast_engine/store.py:18-73`<br>`yscb/source/ast/ast_engine/slicer.py:83-85`<br>`yscb/source/ast/module_entry.py:30` | `D2` | `[P1]` | `[Mode A]` 死碼與殘留轉發殼：`sdk.py::MemberCategoryFilter` 全倉 0 程式碼引用；`store.py` 殘留 12 項自身未使用的 `store_codec` / `store_schema` `Mode B` 轉匯出（其中 `decode_imports_json` 0 外部透過 `store` 引用）；`slicer._matches_outline_filters` 為單處呼叫 2 行轉發殼；`module_entry.py:30` 混用非相對匯入 `from ast_engine._prof` | `S2`, `S6` |
| `[P1-02]` | `yscb/source/ast/ast_engine/grammar_registry.py:25-37, 124-129, 277-288, 321-333, 397-461`<br>`yscb/source/ast/ast_engine/grep_service.py:30-48`<br>`yscb/source/ast/ast_engine/hashing.py:136-148`<br>`yscb/source/ast/ast_engine/l0_service.py:409-420` | `D2` / `D3` | `[P1]` | `grammar_registry.py` 並存實例級無上限快取與模組全域有界快取（`_THREAD_PARSERS`、`_GLOBAL_QUERY_CACHE` 在生產端 0 次命中）；無鎖 FIFO 淘汰迴圈跨 4 檔重複手寫 5 次，且後 4 處缺漏 `order` 佇列 `max_entries * 2` 防膨脹保護 | `S3` |
| `[P1-03]` | `yscb/source/ast/ast_engine/{l0_service.py:51,546, selector.py:273, grep_service.py:197, snapshot_ready.py:31,67,154,167, engine.py:207, find_query.py:30}`<br>`yscb/source/ast/module_entry.py:441-577, 598-610` | `D3` | `[P1]` | 跨檔重複控制流與規則骨架：`strip_dot_slash` 重複 3 處；聯集／精確空間匹配重複 3 處；`AST_CATCH_UP_SYNC_REF` 搶占降級重複 3 處；歧義候選前 15 筆卡片逐字重複 2 處；CSV 切分重複 4 處；5 支拓撲 CLI 方法重複 `load_config` 轉發骨架 | `S3` |
| `[P1-04]` | `yscb/source/ast/ast_engine/graph_traversal.py:326-632`<br>`yscb/source/ast/ast_engine/find_query.py:101-337`<br>`yscb/source/ast/ast_engine/selector.py:146-241` | `D3` | `[P1]` | 查詢與遍歷巨型程序／深巢狀：`traverse_edges_from_snapshot` 長達 `307L`（串聯 6 大階段、逾 35 個局部變數）；`query_nodes_from_snapshot` 長達 `237L`（內嵌 4 層巢狀分塊閉包並回傳無名 5 元組）；`extract_signature_param_inner` `96L` 達 6 層巢狀 | `S1`, `S4`, `S5` |
| `[P1-05]` | `yscb/source/ast/ast_engine/linker.py:273-623, 883-1056`<br>`yscb/source/ast/ast_engine/store_planner.py:205-519` | `D3` | `[P1]` | 連結與規劃巨型高巢狀程序：`load_body_only_context` 長達 `315L`（含 2 個閉包與 16 跳 5 層巢狀 BFS）；`_pass2_imports` 長達 `226L`（Barrel 不動點迴圈達 6 層巢狀）；`_resolve_single_edge` `174L`；`_resolve_module_file` `123L`（5 層巢狀） | `S1`, `S4` |
| `[P1-06]` | `yscb/source/ast/ast_engine/parsers/treesitter_driver.py:631-726, 865-1032`<br>`yscb/source/ast/ast_engine/l0_service.py:224-358, 474-568`<br>`yscb/source/ast/ast_engine/parsers/custom_parsers.py:275-355, 416-526` | `D3` | `[P1]` | L0 解析長程序與深巢狀：`TreeSitterDriver.parse_file` `168L`（5 層巢狀）、`L0Service.parse_files` `135L`、`parse_spice_items` `111L`（含 4 個內嵌閉包）、`refine_markdown_items` `81L`（5 層巢狀） | `S1`, `S4` |
| `[P1-07]` | `yscb/source/ast/ast_engine/grep_service.py:290, 317, 454, 546`<br>`yscb/source/ast/ast_engine/linker.py:883, 1059`<br>`yscb/source/ast/ast_engine/parsers/{treesitter_driver.py:303,526,589, regions.py:61}`<br>`yscb/source/ast/ast_engine/{store_planner.py:34,205, sync_engine.py:501,897,1075}` | `D4` | `[P1]` | 超長鬆散位置參數（`7–13` 個參數）與無名 Tuple 狀態傳遞：`_GrepTarget` 為無名 6 元 Tuple、`_resolve_single_edge`（13 參數）、`_collect_inline_host_edges`（12 參數）、`_scan_file_patterns` / `_freeze_symbol_list` / `_build_symbol_parts` / `_extract_regions_single_layer` / `_link_and_write_dirty_edges`（各 10 參數） | `S5` |
| `[P2-01]` | `yscb/source/ast/ast_engine/{find_query.py:130,242,283, graph_traversal.py:39-73,143, grep_service.py:269,503,616, store_planner.py:156,399,600}`<br>`yscb/source/ast/ast_engine/parsers/{treesitter_driver.py:156,472,476,685, ts_helpers.py:63,116, custom_parsers.py:284,294,339,507}` | `D5` | `[P2]` | 散落之魔法截斷長度（`60`/`100`/`120`/`140`/`240`/`260`/`564`/`4096`）、分塊／BFS 跳數常數（`16`/`50`/`100`/`500`）與硬編碼 SQL 結果列數字下標（`r[15]`、`r[16]`、`r[0..14]`） | `S5` |
| `[P2-02]` | `yscb/source/ast/ast_engine/{linker.py:152,200,540,899-1028, selector.py:216,325-379, store_codec.py:303-312}` | `D3` / `D5` | `[P2]` | 多處 `# Tier 0..4` / `# 1a.` 章節分隔註解可由 `S1` 具名階段函式自然取代；`store_codec.py`、`graph_traversal.py` 與 `find_query.py` 對 SQLite 整數欄位存在 `int(str(r[i]))` 雙重字串轉型微冗餘 | `S1` |
| `[P2-03]` | `yscb/source/ast/README.md:3` vs `yscb/source/ast/manifest.json:9` | `D5` | `[P2]` | 套件 `README.md:3` 記載 `requires core >=2.0.0.0`，與 `manifest.json:9` 實際宣告之 `"core": ">=2.0.1.0"` 存在輕微雙層文件版本漂移 | — |

---

### 2.3 `P0` 關鍵缺陷、快取／例外漏洞與正交變更軸深度剖析

#### 1. `[P0-01]` `collect_status_stats` 空間組態雜湊入參錯位（`sync_engine.py:287-292, 362-374`、`module_entry.py:306-317`）

- **實證根因**：
  - `sync_index`（`sync_engine.py:1199-1205`）與 `ensure_snapshot_ready`（`snapshot_ready.py:67, 96`）一律以全量已配置空間 `configured_spaces = normalize_space_ids((), fallback=reg.spaces or cfg.default_spaces)` 計算並寫入 `ast_meta['ast_config_hash']`。
  - 反觀 `AstModule.status`（`module_entry.py:306-317`）先將使用者傳入之 `-s/--spaces` 子集展開為 `target_spaces`，再呼叫 `collect_status_stats(ctx, store, reg, target_spaces)`（未傳入 `configured_spaces` 或預先算妥之 `cfg_hash`）；而 `collect_status_stats` 在 `sync_engine.py:362` 竟執行 `cur_cfg_hash = compute_ast_config_hash(registry, registry.spaces or target_spaces)`。
  - 當 `registry.spaces` 為空（透過 `AstConfig.default_spaces` 配置多個空間，或單元測試構造 `GrammarRegistry`）且呼叫端指定子集空間 `-s <subset>` 時，`registry.spaces or target_spaces` 退化為子集 `target_spaces`，導致 `cur_cfg_hash != stored_cfg_hash`：(1) `L364-368` 將 `indexed_gens` 置為 `None`，擊穿 O(1) 水位相等快路徑並強制發起 `ctx.spaces.diff` RPC；(2) `L373-375` 直接將 `any_stale` 設為 `True`，使剛完成同步之索引回報假陽性 `is_stale=True`（同時 `module_entry.py:317` 又以 `reg.spaces or cfg.default_spaces` 重算第二次 `cfg_hash` 填入 `StatusOutput.config_hash`，造成同一回應內雜湊口徑分裂）。
- **無損處方（`S3` / `S5`）**：於 `AstModule.status` 以 `configured_spaces` 計算單次 `cfg_hash = compute_ast_config_hash(reg, configured_spaces)`，並作為顯式參數 `cur_cfg_hash: str`（或 `configured_spaces`）傳入 `collect_status_stats`，確保全模組組態雜湊 100% 單一口徑且每次 `status` / `health_check` 僅計算一次。

#### 2. `[P0-02]` `L0Service` 暖駐 `.scm`／區域快取失步與 `ts.QueryError` 未轉譯穿透（`l0_service.py`、`grammar_registry.py`、`hashing.py`）

- **實證根因**：
  1. **暖駐 Daemon `.scm` 快取永久失步**：`AstModule` 在 Daemon 生命週期內長駐持有單一 `self._l0 = L0Service(reg)`（`module_entry.py:185`）。`L0Service._query_cache: dict[str, str]`（`l0_service.py:190, 195-203`）一旦讀取 `.scm` / `.regions.scm` URI 即永久駐留記憶體，全倉檢索 `_query_cache` 與 `_region_cache` 證實 **零任何清理呼叫**（`AstService.clear_caches()` 於 `engine.py:56-59` 僅清 `_ref_index_cache` 與 `_grep_cache`；`sync_index(rebuild=True)` 亦未清 `l0`）。此外 `_region_cache` 鍵 `(lang.lang_id, grammar_ref, content_hash, req.kinds)`（`l0_service.py:398`）未納入 `.regions.scm` 查詢雜湊。結果：開發者於暖駐模式下原地更新 `config://` 或 `@build` `.scm` 後，即便依守則執行 `python yscb.py ast sync --rebuild`（`HYBRID` 走暖 Daemon），L0 仍讀取舊版 `.scm` 文字重算符號圖。
  2. **`tree_sitter.QueryError` 例外穿透與過寬 `except Exception`**：`GrammarRegistry.load_ts_language`（`grammar_registry.py:247-273`）已嚴謹將 `ImportError` / `AttributeError` 轉譯為 `YscbError(ErrorCode.BUSINESS_FAILURE, ...)`，但緊鄰之 `get_compiled_query`（`L287`）與 `run_query_matches`（`L451`）卻裸呼叫 `ts.Query(...)`。一旦外部貢獻之 `.scm` 含語法錯誤，拋出之原生 `tree_sitter.QueryError` 會直接穿透 `L0Service.parse_files`（`l0_service.py:307`）與 `query_regions`（`L412`）僅攔截 `YscbError` 的批次隔離防線，導致整批解析與 `ast.sync` 崩潰；相對地，`get_combined_query_bundle`（`grammar_registry.py:314`）與 `_build_span_patterns_and_query`（`hashing.py:121, 125`）則使用了違反 `D4` 的 `except Exception:`。
- **無損處方（`S3`）**：(1) 為 `L0Service` 新增 `clear_caches()`（清空 `_query_cache`、`_region_cache`、`_region_order`），於 `AstService.clear_caches()`、`AstService.clean()` 及 `sync_index` 當 `full_rebuild=True` 時聯動呼叫；(2) 將 `_region_cache` 鍵納入該語言 `.regions.scm` 查詢文字雜湊；(3) 於 `get_compiled_query` 與 `run_query_matches` 攔截 `ts.QueryError` 並轉譯為 `YscbError(ErrorCode.BUSINESS_FAILURE, ...)`，同時將兩處 `except Exception:` 精確收斂為 `except ts.QueryError:`。

#### 3. `[P0-03]` `sdk.py`（`1,557L`）三條正交變更軸混雜與私有輔助跨界匯入（`sdk.py` → `sdk/` 純契約套件）

- **實證根因**：在 Core 2.0 暖 RPC 模式中，父行程（Tier-0 Core venv）反序列化 `yscb.ast.sdk` 之 `*Output` DTO 後直接於父行程呼叫 `HumanRenderable.render_text()`，故 `render_text()` 必須留在 `sdk` 純契約邊界內（不可匯入 Tier-1 私有 `ast_engine`）。但將所有程式碼塞入單一 `sdk.py`（`1,557L`）導致三條完全正交的變更軸耦合於一檔：(A) 跨模組穩定 RPC／Contributes／Event DTO 與 12 支 `TaskRef`（約 `780L`）；(B) 選擇器語法解析器（`_KIND_ALIASES`、`parse_selector`、`_split_selector_params`，約 `130L`，且致 `ast_engine/selector.py:12` 與 `slicer.py:25` 匯入私有底線 `_split_selector_params`）；(C) CLI 終端視覺排版、8K/4K 預算摺疊與正規表示式誤用提示（約 `640L`）。
- **平台支援實證與無損處方（`S6`）**：經核驗 `core/execution/runtime/module_loader.py:232-234`、`worker_spawn.py:99`、`contract_compiler.py:968`、`dev/ast_rules.py:476` 與 `dev/testing/worker.py:97-102` 全鏈路原生支援 `sdk/__init__.py` 純契約套件。處方：將 `sdk.py` 拆分為 `yscb/source/ast/sdk/{__init__.py, contracts.py, selector.py, render.py}`，由 `sdk/__init__.py` 原樣轉匯出所有公開符號（維持 `yscb.ast.sdk` 100% 相容與單一型別身分），將 `split_selector_params` 正式公開於 `sdk/selector.py` 供 `ast_engine` 匯入，並同步更新 `TestAstConstitutionalAudit`（`test_e2e_scenarios_and_extensions.py:86`）遍歷檢查 `sdk/*.py`。

#### 4. `[P0-04]` 抽離零鎖唯讀空間狀態／組態雜湊探針，解除唯讀查詢對寫入同步引擎之反向耦合（`sync_engine.py`、`snapshot_ready.py`、`clean_service.py`）

- **實證根因**：`sync_engine.py`（`1,316L`）前半段（`L70-81, L128-390`）實為 100% 零鎖唯讀的空間髒檔探測、水位鍵格式與組態雜湊計算，卻與後半段持鎖寫入引擎綁死於同一檔案。導致：(1) 唯讀前置檢查 `snapshot_ready.py:16-20` 被迫 `from .sync_engine import _META_CONFIG_HASH_KEY, _read_space_dirty_counts, _space_watermark_key, compute_ast_config_hash`，使 `AstService` 任何純讀呼叫在匯入期即拖入 `sync_engine` → `linker` → `store_planner`；(2) `clean_service.py:22-23, 81-83, 93` 重複宣告 `_CONSUMER_ID = "ast"`、`_NON_FATAL_RESET_ERRORS` 並兩度硬編碼 `"space_gen:"` 字串切片。
- **無損處方（`S6`）**：新增下層唯讀模組 `yscb/source/ast/ast_engine/space_status.py`，收納 `AST_CONSUMER_ID`、`META_CONFIG_HASH_KEY`、`NON_FATAL_SPACE_ERRORS`、`space_watermark_key`、`parse_space_watermark_key`、`compute_ast_config_hash`、`read_space_dirty_counts` 與 `collect_status_stats`；讓 `snapshot_ready.py`、`clean_service.py`、`sync_engine.py` 與 `module_entry.py` 單向匯入 `space_status.py`，恢復嚴格單向 DAG。

---

### 2.4 `P1` 與 `P2` 結構耦合、重複骨架、高複雜度程序與資料團塊處方

1. **`[P1-01]`（`D2` → `S2`, `S6`）`[Mode A]` 拔除零引用型別、`store.py` 12 項殘留轉發匯出與套件匯入不一致**：
   - 刪除全倉 0 程式碼／測試引用之 `sdk.py:34` `MemberCategoryFilter`（同步移除 `ast_engine/models.py:43, 215` 與 `docs/ast/reference.md:133`）。
   - `store.py` 於先前四軸拆分後殘留 12 項自身完全未使用的 `store_schema` / `store_codec` 符號轉匯出（`AST_SCHEMA_MIGRATIONS`、`DB_FILENAME`、`SQLITE_IN_CHUNK_SIZE`、`drop_secondary_indexes`、`recreate_secondary_indexes`、`build_space_filter_clause`、`decode_detail_json`、`decode_imports_json`、`encode_detail_json`、`expand_union_target_spaces`、`graph_to_link_record`、`space_key_matches_targets`）；於 `Mode A` 下直接讓各內部模組與測試自定義源匯入並自 `store.py` 移除（完整同步座標見 `§2.5`）。
   - 移除 `slicer.py:83-85` 單點呼叫之 2 行轉發殼 `_matches_outline_filters`；將 `module_entry.py:30` `from ast_engine._prof import prof_scope` 改為 `from .ast_engine._prof import prof_scope` 對齊同檔相對匯入。
2. **`[P1-02]`（`D2` / `D3` → `S3`）收斂雙軌重複 Tree-sitter 快取與跨 4 檔 5 處無鎖 FIFO 淘汰迴圈**：
   - 提煉共用有界無鎖 `fifo_put(store, order, key, value, max_entries)`（保留 `grep_service.py:30-48` 之 `max_order = max_entries * 2` 佇列防膨脹保護），統一替換 `grammar_registry.py:410, 449`、`hashing.py:137` 與 `l0_service.py:410` 之 4 處缺漏佇列上限的手寫淘汰迴圈。
   - 為 `GrammarRegistry._ts_query_cache`、`_combined_query_cache` 與 `_thread_parsers.parsers` 補齊有界上限；拔除生產端 0 次命中的模組全域冗餘快取 `_THREAD_PARSERS` 與 `_GLOBAL_QUERY_CACHE`，讓 `parse_tree_bytes` 與 `run_query_matches` 收斂至單一快取路徑。
3. **`[P1-03]`（`D3` → `S3`）聚合 6 組跨檔重複業務規則與控制流骨架（嚴守 20% 分歧防護）**：
   - **路徑前導 `./` 正規化**：將 `l0_service.py:51` (`_strip_dot_slash`)、`selector.py:273` (`strip_dot_slash`) 與 `grep_service.py:201` 內聯迴圈統一至 `models.py::strip_dot_slash`。
   - **聯集／精確空間匹配**：將 `module_entry.py:598-610` (`_bg_sync`) 與 `snapshot_ready.py:31-45` (`validate_requested_spaces`) 之手寫 `/name` 後綴與 `owner/name` 聯集匹配收斂複用 `store_codec.py` 之空間匹配原語。
   - **追平同步與 `TASK_PREEMPTED` 降級骨架**：將 `snapshot_ready.py:67-79, 154-164, 167-177` 三處重複之 `ctx.call(AST_CATCH_UP_SYNC_REF, ...)` + `TASK_PREEMPTED` 降級分支收斂為單一 `_call_catch_up_or_degrade(ctx, spaces, fallback_dirty)` 輔助函式。
   - **歧義候選卡片與 CSV 切分與拓撲 CLI 門面**：統一 `engine.py:207-214` 與 `l0_service.py:546-553` 逐字重複之前 15 筆歧義格式化器；統一 `find_query.py:30`、`grep_service.py:197`、`slicer.py:76`、`sdk.py:678` 之 CSV 權杖解析；於 `module_entry.py:441-577` 提煉 `_traverse_cli(ctx, ...)` 供 `callers`/`callees`/`impact`/`hierarchy`/`refs` 共用（保留 5 個獨立 CLI 輸入 DTO 與 `@task` 宣告）。
4. **`[P1-04]`（`D3` → `S1`, `S4`, `S5`）查詢與遍歷層巨型函式階段拆解**：
   - `graph_traversal.py::traverse_edges_from_snapshot`（`L326-632`，`307L`）：拆解為 `_resolve_traversal_seeds`、`_run_bounded_bfs_hops`、`_augment_self_and_external_refs`、`_hydrate_active_layer_edges` 四個具名線性階段（每段 `35–65L`）。
   - `find_query.py::query_nodes_from_snapshot`（`L101-337`，`237L`）：拆解為 `_build_find_sql_predicates`、`_fetch_chunked_symbol_rows`（消除 `L229-241` 4 層閉包巢狀）、`_rank_and_paginate_query_matches`、`_execute_window_paginated_query`，並將無名 5 元組回傳值封裝為具名 `_SnapshotFindResult` `dataclass`。
   - `selector.py::extract_signature_param_inner`（`L146-241`，`96L`）：將 `L171-202` 6 層字元掃描巢狀提煉為 `_match_callable_name_at(signature, pos, want, op_tail)` 衛句輔助函式，壓平至 `<=3` 層。
5. **`[P1-05]`（`D3` → `S1`, `S4`）連結器與儲存規劃器巨型深巢狀程序拆解（不拆檔）**：
   - `linker.py::_pass2_imports`（`L398-623`，`226L`）：拆為 `_resolve_direct_file_imports` 與 `_expand_barrel_reexports_fixed_point`，並以早退衛句將 `L561-619` 之 6 層巢狀壓平至 `<=3` 層；`_resolve_single_edge`（`L883-1056`，`174L`）按 Tier 1–4 瀑布提煉 `_try_resolve_receiver_member`、`_try_resolve_import_binding`、`_try_resolve_global_tier4`；`_resolve_module_file`（`L273-395`，`123L`）壓平相對／點分模組分支至 `<=3` 層。
   - `store_planner.py::load_body_only_context`（`L205-519`，`315L`）：解除 2 個內嵌閉包，拆為 `_collect_dirty_lookup_seeds`、`_expand_16hop_type_frontier`（壓平 `L399-468` 5 層巢狀）、`_assemble_neighbor_records` 三階段。
6. **`[P1-06]`（`D3` → `S1`, `S4`）L0 Tree-sitter 驅動與自訂剖析器階段拆解**：
   - `treesitter_driver.py::TreeSitterDriver.parse_file`（`L865-1032`，`168L`）：將查詢執行與 span 收集迴圈（`L900-947`，5 層巢狀）提煉為 `_execute_file_queries`；`l0_service.py::L0Service.parse_files`（`L224-358`，`135L`）將 `custom_buckets` 派發段（`L313-344`）提煉為 `_dispatch_custom_parser_buckets`；`custom_parsers.py::parse_spice_items`（`L416-526`，`111L`）解除 4 個內嵌閉包，`refine_markdown_items`（`L275-355`）提煉單行圍欄／連結／反引號擷取輔助函式將巢狀壓平至 `<=3` 層。
7. **`[P1-07]`（`D4` → `S5`）封裝超過 6–13 個位置參數與無名 Tuple 資料團塊**：
   - `grep_service.py`：將無名 6 元組 `_GrepTarget = tuple[SemanticUri, str, str, int, int, bool]`（`L290`）升級為 `@dataclass(frozen=True, slots=True) class _GrepTarget`，並封裝 `_GrepPatternPlan` 將 `_scan_file_patterns`（10 參數）、`_resolve_entry_uri`（9 參數）、`_read_file_bytes_cached`（7 參數）收斂至 `<=5` 參數。
   - `linker.py`：封裝 `_Pass4LinkContext(idx, hierarchy, partial_peers, ref_resolve_cache)` 與 `_FileResolveScope(file_rec, bindings, self_aliases, super_aliases, active_wildcards)`，將 `_resolve_single_edge`（13 參數）與 `_expand_resolved_edges`（8 參數）收斂至 `<=5` 參數。
   - `treesitter_driver.py` / `regions.py` / `store_planner.py` / `sync_engine.py`：以 `_InlineEdgeScanCtx`、`_RegionLayerCtx`、`_BodyOnlyContextPlan`（取代無名 4 元巢狀 `dict` Tuple）與 `_BodySyncDeltaStats`（取代 `list[tuple[tuple[str, ...], int, bool]]`）消除 `8–12` 參數簽名。
8. **`[P2-01]`–`[P2-03]`（`D5` / `D3`）局部打磨**：將散落之截斷長度與分塊常數提升為模組頂層 `Final[int]` 具名常數，對齊 `SYMBOL_SELECT_COLS` / `edges` 查詢列索引常數並移除對已知 SQLite `INTEGER` 欄位的 `int(str(r[i]))` 雙重轉型；以 `S1` 具名函式取代 `# Tier 0..4` 分隔註解；同步更新 `yscb/source/ast/README.md:3` 為 `requires core >=2.0.1.0`。

---

### 2.5 `[Mode A]` 雙重驗證（`ast refs` + `ast grep`）刪碼／收斂清單與同步更新呼叫方座標

每一項刪除、轉匯出拔除與簽名收斂均已通過全倉（685 檔）`python yscb.py ast refs` 與 `python yscb.py ast grep` 雙重交叉查驗，確認零漏網動態反射、零跨模組破壞：

| 目標符號與定義座標 | 處置動作（`Mode A`） | `ast refs` 靜態引用數 | `ast grep` 全倉字面命中 | 必須同步更新之呼叫方精確座標（Callers to Update in Sync） |
| :--- | :---: | :---: | :---: | :--- |
| `yscb/source/ast/sdk.py:34` `MemberCategoryFilter` | **直接刪除** | 1（僅文件） | 3 檔 4 處 | `yscb/source/ast/ast_engine/models.py:43, 215`（移除轉匯出）；`docs/ast/reference.md:133`（移除型別表列） |
| `yscb/source/ast/ast_engine/store.py:21, 50` `decode_imports_json` 轉匯出 | **自 `store.py` 移除**（保留 `store_codec.py:175`） | 1（僅 `store_codec:359` 內部） | 2 檔 4 處 | 無外部透過 `store` 匯入者（0 處呼叫方需改） |
| `yscb/source/ast/ast_engine/store.py:18-38, 40-73` 其餘 11 項 `Mode B` 轉匯出（`AST_SCHEMA_MIGRATIONS`、`DB_FILENAME`、`SQLITE_IN_CHUNK_SIZE`、`drop_secondary_indexes`、`recreate_secondary_indexes`、`build_space_filter_clause`、`decode_detail_json`、`encode_detail_json`、`expand_union_target_spaces`、`graph_to_link_record`、`space_key_matches_targets`） | **自 `store.py` 移除**（改由定義源 `store_schema` / `store_codec` 直連） | 32（跨 11 檔） | 12 檔 | • 改匯入 `store_schema`：`yscb/source/ast/module_entry.py:73`、`yscb/source/ast/ast_engine/find_query.py:13`、`yscb/source/ast/ast_engine/graph_traversal.py:30`、`yscb/source/ast/ast_engine/query_helpers.py:16`、`yscb/source/ast/ast_engine/sync_engine.py:47, 53`、`yscb/source/ast/tests/test_l1_queries_and_cli.py:792, 884`、`yscb/source/ast/tests/test_l1_store_and_sync.py:39, 44, 47`<br>• 改匯入 `store_codec`：`yscb/source/ast/module_entry.py:73`、`yscb/source/ast/ast_engine/clean_service.py:16`、`yscb/source/ast/ast_engine/find_query.py:13`、`yscb/source/ast/ast_engine/graph_traversal.py:30`、`yscb/source/ast/ast_engine/selector.py:23`、`yscb/source/ast/ast_engine/snapshot_ready.py:14`、`yscb/source/ast/ast_engine/sync_engine.py:48, 50`、`yscb/source/ast/tests/test_l1_queries_and_cli.py:884`、`yscb/source/ast/tests/test_l1_store_and_sync.py:46, 48` |
| `yscb/source/ast/ast_engine/slicer.py:83-85` `_matches_outline_filters` | **刪除 2 行轉發殼** | 1 | 1 檔 2 處 | `yscb/source/ast/ast_engine/slicer.py:96`（內聯呼叫 `_node_visibility_and_mods` + `matches_outline_filter_values`） |
| `yscb/source/ast/ast_engine/grammar_registry.py:32-36` `_THREAD_PARSERS`、`_GLOBAL_QUERY_CACHE` 全域雙軌快取 | **移除全域快取**（統一走 `GrammarRegistry` 有界實例快取） | 0 外部引用 | 1 檔（定義檔）+ 2 測試檔無參呼叫 | `yscb/source/ast/ast_engine/parsers/regions.py:90, 276`、`yscb/source/ast/ast_engine/parsers/treesitter_driver.py:545, 549, 803, 880, 920, 925`、`yscb/source/ast/tests/test_sdk_and_registry.py:162-163, 243-246`、`yscb/source/ast/tests/test_l0_treesitter_and_regions.py:544-564` |
| `yscb/source/ast/sdk.py:460` `_split_selector_params` + `sdk.py` → `sdk/` 套件化 | **公開為 `split_selector_params`** 並由 `sdk/__init__.py` 維持全量門面相容 | 2（+2 處跨檔匯入） | 3 檔 7 處（`sdk.py` 測試檢查 1 處） | `yscb/source/ast/ast_engine/selector.py:12, 248`、`yscb/source/ast/ast_engine/slicer.py:25, 176, 205`；同步更新憲法測試 `yscb/source/ast/tests/test_e2e_scenarios_and_extensions.py:86` 掃描 `(ast_mod_root / "sdk").rglob("*.py")` 及 `docs/ast/{README,DESIGN_NOTES}.md` |
| `yscb/source/ast/ast_engine/l0_service.py:51` `_strip_dot_slash` 與 `selector.py:273` `strip_dot_slash` | **合併至 `models.py::strip_dot_slash`** | 11 | 3 檔 13 處 | `yscb/source/ast/ast_engine/l0_service.py:51, 89, 99, 115, 272, 458, 460`、`yscb/source/ast/ast_engine/selector.py:273, 282, 283, 380`、`yscb/source/ast/ast_engine/find_query.py:12, 46`、`yscb/source/ast/ast_engine/grep_service.py:201-203` |
| `yscb/source/ast/ast_engine/sync_engine.py:70-76, 128-390` 空間狀態／組態雜湊探針抽離至 `space_status.py` | **搬移並公開常數與探針** | 12 | 5 檔 | `yscb/source/ast/module_entry.py:74, 313-317`、`yscb/source/ast/ast_engine/snapshot_ready.py:16-20, 95-98`、`yscb/source/ast/ast_engine/clean_service.py:22-23, 81-83, 93`、`yscb/source/ast/ast_engine/sync_engine.py:70-81, 128-390`、`yscb/source/ast/tests/test_l1_store_and_sync.py:57, 398-409, 578` |

---

### 2.6 測試套件六大壞味道審計（`T-01`–`T-06`）

對 `yscb/source/ast/tests/` 全部 8 支測試 `.py` 檔（共 16 個測試類別、58 支測試方法 + 1 支共用輔助模組）逐行審查結果如下：

1. **`[T-01]` 空洞／條件護欄斷言（發現 3 處局部瑕疵，整體斷言密度高）**：
   - `yscb/source/ast/tests/test_l0_treesitter_and_regions.py:604-608`：`self.assertTrue(call_counts)` 僅驗證字典非空，隨後將核心參數計數斷言包在 `for expr, cnt in call_counts.items(): if expr.lower() in ("f", "foo"): self.assertEqual(cnt, 2)` 條件內——若 `f`/`foo` 漏擷取（僅擷取到 `g`/`bar`），測試將靜默跳過斷言並通過。應改為直接斷言 `"f" in call_counts`（或 `"foo" in call_counts`）且值為 `2`。
   - `yscb/source/ast/tests/test_e2e_scenarios_and_extensions.py:95-97`：`if core_contrib_path.exists():` 將 `contributes/core.json` 僅能註冊 `health_checks` 的憲法級檢查包於 `if exists()` 內；應改為無條件斷言 `self.assertTrue(core_contrib_path.is_file())` 後直接驗證鍵集合。
   - `yscb/source/ast/tests/test_e2e_scenarios_and_extensions.py:440`：`self.assertGreaterEqual(s1.value.elapsed_ms, 0.0)` 屬恆真填充斷言，應移除並併入預設軌道同步測試。
   - *反證排除（非 `T-01`）*：`test_l0_treesitter_and_regions.py:59-68, 129, 141-145, 198-210` 之 `if isinstance(..., CallableDetail):` 均緊接於 `self.assertIsInstance(...)` 之後，僅供靜態型別收窄（Mypy／Pyright type narrowing），絕非靜默跳過。
2. **`[T-02]` 碎片化、重型 Fixture 錯置與跨檔重複測試替身（檔案級 1:1 健康，方法／替身級需收斂）**：
   - **檔案級 1:1 評估**：8 支檔案（1 支共用輔助 `_ast_space_helper.py` + 7 支子系統對齊之 `test_*.py`）完全無工單號、日期或波次碎片檔（**檔案級處置：`Keep: 8, Merge: 0, Delete: 0`**）。
   - **跨檔記憶體 SQLite 與 Fake 替身重複 8 次**：`test_l1_store_and_sync.py:73-115` 已定義 `_SqliteMemTx` 與 `_init_mem_db()`，但 `test_l1_queries_and_cli.py:794-851, 886-942` 又重複手寫兩套 `AST_SCHEMA_MIGRATIONS` 建表迴圈與兩套 `_MemReader`；且兩檔在 `test_l1_store_and_sync.py:422-448, 593-617, 678-722, 821-832, 1182-1206` 與 `test_l1_queries_and_cli.py:1012-1028, 1061-1079, 1277-1288` 重複手刻 8 套 `_FakeSpaces` / `_FakeCtx` / `_FakeDb`（約 `180L` 重複樣板）。應統一上提至 `_ast_space_helper.py`。
   - **純記憶體邏輯測試誤掛重型 `WorkspaceTestFixture` / `@e2e_test`**：
     * `test_l0_custom_outline_slicer.py:348-493`：`test_parenthesized_section_selector_and_docstring_only_skeleton` 與 `test_balanced_sig_param_extraction_and_non_lf_custom_parser_offsets` 完全未使用 `self.sandbox` 或 `self.client()`，卻掛在 `WorkspaceTestFixture` 類別下白白承受沙盒磁碟初始化開銷；應拆至同檔 `TestL0CustomSlicerLogical(LogicalTestFixture)`。
     * `test_e2e_scenarios_and_extensions.py:408-440`：`test_body_only_40_files_fast_path_benchmark` 標註了 `@e2e_test`（預設軌道跳過），實則僅在行程內呼叫 `self.client().call(AST_SYNC_REF, ...)` 而非子行程 CLI，且與 `test_l1_store_and_sync.py::TestL1SyncWorkspace` 職責重疊；應將其 40 檔 `rewritten_edge_files <= 1` 斷言併入 `TestL1SyncWorkspace::test_body_only_contract_relink_healing_and_rebuild_parity`。
   - **跨檔重複微斷言**：泛型選擇器 `parse_selector("...Open(Dictionary<string, int>, bool)")` 跨 3 檔重複斷言（`test_e2e_scenarios_and_extensions.py:101`、`test_l1_queries_and_cli.py:329`、`test_sdk_and_registry.py:85`）；`_apply_ordinal_and_params` 跨 `test_sdk_and_registry.py:213` 與 `test_l0_custom_outline_slicer.py:381` 分散測試；標準庫 `stdlib_ast.parse` 非遮蔽跨 `test_sdk_and_registry.py:31` 與 `test_e2e_scenarios_and_extensions.py:66` 重複。
3. **`[T-03]` 墓碑斷言與過時殘留（零 `hasattr` 墓碑，3 處舊版權限／清場殘留）**：
   - 全測試集 **零** `assertFalse(hasattr(...))` 墓碑測試。
   - 過時殘留：(1) `test_l1_queries_and_cli.py:187` 與 `test_l1_store_and_sync.py:1056, 1330` 呼叫已降級為 `[CONDITIONAL]` 之 `AST_CLEAN_REF` 時仍殘留舊版 `[GATED]` 的 `approval_scope=frozenset({TaskId("ast.clean")})`；(2) `test_l1_queries_and_cli.py:190-200` 在已標註 `@requires(TestRequirement.ISOLATED_SANDBOX)` 之方法內仍保留手動遞迴刪除前序測試目錄 `("ui", "billing", "core_a", "pkg", "docs")` 的歷史防禦碼；(3) 配合 `[P1-02]` 移除全域雙軌快取時，同步更新 `test_sdk_and_registry.py:162-163, 243-246` 改測 `GrammarRegistry` 實例快取隔離。
4. **`[T-04]` 反向跨層耦合與靜態文檔字串檢查（100% Clean / Pass）**：
   - 經 `ast grep` 全量核驗，`tests/` **零**匯入或 `patch` 任何上層選用模組（`knowledge-db`、`agents-workflow`、`vscode-support`、`gdrive-workspace`、`gcp-support`）；`TestAstConstitutionalAudit` 僅驗證本模組 `manifest.json`、`contributes/*.json` 與 `ast_engine/` 零語言分支憲法約束，無以靜態文檔 grep 冒充管線測試之情事。
5. **`[T-05]` 共享沙盒狀態污染風險（發現 3 個 `WorkspaceTestFixture` 類別缺漏 `ISOLATED_SANDBOX`）**：
   - 所有測試均嚴格運行於 `self.sandbox` 內且 `sqlite3.connect` 皆包於 `try...finally: conn.close()`，絕不污染真實工作區或 `git status`。
   - **惟發現同 Worker 共享沙盒交叉污染隱患**：`TestExternalExtensionParityAndContracts`（`test_e2e_scenarios_and_extensions.py:115, 192`，直接寫入 `yscb_root/.modules/extdonor/contributes/ast.json` 且無 `addCleanup`）、`TestL1QueriesAndSelectors`（`test_l1_queries_and_cli.py:39, 43`，改寫 `yscb_root/config/{core,ast}/contribute.json` 並建立 `index.db`）及 `TestAstStatusWorkspace`（`test_sdk_and_registry.py:252, 261`，斷言零空間配置 `out.spaces == ()` 且 `index.db` 不存在）皆未標註 `@requires(TestRequirement.ISOLATED_SANDBOX)`。若測試排程器將三者分派至同一共享沙盒 Worker，前兩者留下的 `contribute.json` / `.modules/extdonor` / `index.db` 將直接破壞 `TestAstStatusWorkspace` 的零空間前提。應為此 3 個突變 `yscb_root` 組態／模組樹或依賴空庫狀態的類別補齊 `@requires(TestRequirement.ISOLATED_SANDBOX)`（或 `addCleanup`）。
6. **`[T-06]` 負向與邊界防禦缺口（需補齊 `ET-AST-01`–`ET-AST-04`）**：
   - **`ET-AST-01`（損毀 `.scm`／`.regions.scm` 查詢語法與殘缺源碼 CST `ERROR` 節點容錯）**：補測外部貢獻非法 `.scm` 查詢語法時 `parse_files` / `query_regions` 攔截轉譯為 `ErrorCode.BUSINESS_FAILURE`（單檔寫入 `errors` 字典、不拖垮同批合法檔案，對應 `[P0-02]`），以及未閉合括號／截斷語法源碼在 `outline` / `slice` / `query_regions` 下不崩潰且可恢復已閉合兄弟符號。
   - **`ET-AST-02`（磁碟真實損毀 `index.db` 與損毀 JSON 欄位恢復閉環）**：目前僅有 lambda 模擬之 `test_store_storage_corrupt_adds_remediation_hint`；需在隔離沙盒寫入真實亂碼位元組至 `storage.local/ast/index.db`，驗證 `ast status` / `ast find` / `ast sync` 回傳 `STORAGE_CORRUPT` 與修復提示，且執行 `ast clean`（`COLD_ONLY`）後可完整重建恢復；另補測 `store_codec.decode_detail_json` / `decode_imports_json` 面對異常 JSON 之防禦。
   - **`ET-AST-03`（`default_spaces` 子集 `-s` 組態雜湊一致性與暖駐 `.scm` 原地更新 `--rebuild` 失效閉環）**：直接回歸驗證 `[P0-01]`（`default_spaces=("/a", "/b")` 同步後呼叫 `status(spaces=("/a",))` 必為 `is_stale=False`）與 `[P0-02]`（同一 `L0Service` / Daemon 實例內更新 `.scm` / `.regions.scm` 後執行 `sync(rebuild=True)` 或 `clear_caches()` 立即生效新查詢規則）。
   - **`ET-AST-04`（非法參數邊界、越界序號選擇器與多空間部分權限拒絕降級）**：補測 `GrepInput(patterns=("x",), limit=-1)` 拋出 `CODEC_VALIDATION_FAILED`、越界序號 `Foo#99` 解析為 `NOT_FOUND`（`exit_code=1`）、對無返回值之 `class` 切片 `-p return_type` 回傳結構化項目錯誤（`exit_code=1`），以及多空間批次 `status_many` / `diff_many` 單一空間拋出 `ACCESS_DENIED` 時自動逐空間降級且不丟失其餘健康空間。

---

### 2.7 測試套件 1:1 檔案級與方法級完整收斂映射表

#### 2.7.1 檔案級 1:1 歸屬總表（全 8 支測試檔：`Keep: 8` / `Merge: 0` / `Delete: 0`）

| 現有測試檔案 | 對應生產子系統（1:1 SSOT） | 檢出味道 | 檔案級處置 | 核心淨化與補強動作摘要 |
| :--- | :--- | :---: | :---: | :--- |
| `yscb/source/ast/tests/_ast_space_helper.py` | 測試沙盒空間配置與共用記憶體 SQLite／Fake 替身底座 | `[T-02]` | **Keep**（擴充共用替身） | 保留 `configure_test_ast_space`，並收攏跨 `test_l1_store_and_sync.py` 與 `test_l1_queries_and_cli.py` 重複 8 次之 `SqliteMemTx`、`init_ast_mem_db()`、`FakeAstSpaces`、`FakeAstCtx` |
| `yscb/source/ast/tests/test_sdk_and_registry.py` | `sdk/`（DTO、`Span`、`parse_selector`）+ `grammar_registry.py` | `[T-02]`, `[T-03]`, `[T-05]`, `[T-06]` | **Keep** | 為 `TestAstStatusWorkspace` 補齊 `@requires(TestRequirement.ISOLATED_SANDBOX)`；收斂全倉重複之 `parse_selector` 案例至此檔；更新雙軌全域快取斷言至實例有界快取；新增 `ET-AST-01a`（非法 `.scm` `QueryError` 轉譯） |
| `yscb/source/ast/tests/test_l0_treesitter_and_regions.py` | `l0_service.py`、`hashing.py`、`parsers/{treesitter_driver,regions,ts_helpers}.py` | `[T-01]`, `[T-06]` | **Keep** | 修正 `L604-608` 條件式 `if expr.lower() in ("f", "foo"):` 斷言；新增 `ET-AST-01b`（殘缺語法 CST `ERROR` 節點容錯）與 `ET-AST-03b`（`_query_cache` / `_region_cache` 失效與 `.regions.scm` 雜湊隔離） |
| `yscb/source/ast/tests/test_l0_custom_outline_slicer.py` | `parsers/custom_parsers.py`、`slicer.py`（L0 `outline` / `slice`） | `[T-02]`, `[T-06]` | **Keep** | 將 `L348-493` 兩支零 I/O 純邏輯測試拆至同檔 `TestL0CustomSlicerLogical(LogicalTestFixture)` 免除沙盒開銷；補齊 `ET-AST-04a`（缺失槽位 `-p return_type` 負向錯誤碼） |
| `yscb/source/ast/tests/test_l1_linker.py` | `linker.py`、`link_types.py`（4-Pass 確定性連結器） | 無（Clean） | **Keep** | 6 支純邏輯測試結構緊湊、覆蓋完整（含 400 檔壓力與 `TASK_CANCELLED` 中斷），原樣保留 |
| `yscb/source/ast/tests/test_l1_store_and_sync.py` | `store*.py`、`sync_engine.py`、`space_status.py`、`clean_service.py` | `[T-02]`, `[T-03]`, `[T-06]` | **Keep** | 上提 `_SqliteMemTx`/`_init_mem_db` 至 `_ast_space_helper.py`；移除 2 處過時 `approval_scope`；吸收 `test_e2e` 之 40 檔 `body_only` 斷言；補齊 `ET-AST-02`（真實損毀 `index.db` 恢復）與 `ET-AST-03a`（`default_spaces` 子集 `-s` `status` 零誤判） |
| `yscb/source/ast/tests/test_l1_queries_and_cli.py` | `engine.py`、`selector.py`、`find_query.py`、`query_helpers.py`、`graph_traversal.py`、`outline_merge.py`、`snapshot_ready.py`、`grep_service.py` | `[T-02]`, `[T-03]`, `[T-05]`, `[T-06]` | **Keep** | 為 `TestL1QueriesAndSelectors` 補 `ISOLATED_SANDBOX`；移除 `L187` 過時 `approval_scope` 與 `L190-200` 歷史手動刪檔；改用 `_ast_space_helper` 共用記憶體 DB／Fake 替身；補齊 `ET-AST-04b`（`grep --limit -1`、越界 `Foo#99`、多空間 `ACCESS_DENIED` 降級） |
| `yscb/source/ast/tests/test_e2e_scenarios_and_extensions.py` | `module_entry.py` 13 支 CLI E2E、外部 `contributes/ast.json` 擴充契約、憲法級靜態守則 | `[T-01]`, `[T-02]`, `[T-05]` | **Keep** | 修正 `L95` `if core_contrib_path.exists():` 為硬斷言並支援 `sdk/*.py` 套件掃描；為 `TestExternalExtensionParityAndContracts` 補 `ISOLATED_SANDBOX`；將非 CLI 之 `test_body_only_40_files_fast_path_benchmark` 併入 `test_l1_store_and_sync.py` |

#### 2.7.2 方法級完整 1:1 對映表（全 8 檔 16 類別 63 支現有測試方法 + 共用輔助 + 新增負向案例）

| 來源檔案與類別／方法（含行號） | 目標歸屬檔案與類別 | 味道標籤 | 方法級處置 |
| :--- | :--- | :---: | :--- |
| `_ast_space_helper.py::configure_test_ast_space` (`L9-30`) | `_ast_space_helper.py` | `[T-02]` | **Keep & Extend**：擴充收納共用 `SqliteMemTx`、`init_ast_mem_db()`、`FakeAstSpaces`、`FakeAstCtx` |
| `test_sdk_and_registry.py::TestSdkIdentityAndSpan.test_stdlib_ast_not_shadowed_and_sdk_identity_matches` (`L31-36`) | 同檔同類別 | `[T-02]` | **Keep**（專職驗證 `models` 與 `yscb.ast.sdk` 單一型別身分 `assertIs`） |
| `test_sdk_and_registry.py::TestSdkIdentityAndSpan.test_span_trailing_newline_convergence_and_ops` (`L38-47`) | 同檔同類別 | 無 | **Keep** |
| `test_sdk_and_registry.py::TestSdkIdentityAndSpan.test_symbol_detail_union_discriminators_and_immutability` (`L49-67`) | 同檔同類別 | 無 | **Keep** |
| `test_sdk_and_registry.py::TestParseSelector.test_selector_matrix_cases` (`L73-94`) | 同檔同類別 | `[T-02]` | **Method-Merge**：吸收 `test_e2e:101` 與 `test_l1_queries:329` 重複之巢狀泛型參數選擇器案例 |
| `test_sdk_and_registry.py::TestParseSelector.test_selector_rejects_empty_or_missing_name` (`L96-100`) | 同檔同類別 | 無 | **Keep** |
| `test_sdk_and_registry.py::TestGrammarRegistry.test_extension_vs_inline_only_dialect_and_space_norm` (`L106-148`) | 同檔同類別 | 無 | **Keep** |
| `test_sdk_and_registry.py::TestGrammarRegistry.test_lazy_grammar_load_and_query_cursor_execution` (`L150-211`) | 同檔同類別 | `[T-03]` | **Keep & Update**：配合 `[P1-02]` 改透過 `GrammarRegistry` 實例快取呼叫解析與查詢 |
| `test_sdk_and_registry.py::TestGrammarRegistry.test_selector_params_filtered_before_ordinal_and_query_cache_identity` (`L213-249`) | 同檔（查詢快取段）+ `_apply_ordinal_and_params` 遷至 `test_l1_queries_and_cli.py` | `[T-02]`, `[T-03]` | **Split-Relocate**：`_apply_ordinal_and_params` 歸入 L1 選擇器邏輯測試；此處專測 `GrammarRegistry` 多語言查詢快取隔離與有界淘汰 |
| `test_sdk_and_registry.py::TestAstStatusWorkspace.test_ast_status_runs_in_tier1_sandbox` (`L255-277`) | 同檔同類別 | `[T-05]` | **Keep & Isolate**：補齊 `@requires(TestRequirement.ISOLATED_SANDBOX)` 防共享沙盒殘留空間干擾 |
| *(新增)* `ET-AST-01a`：`test_malformed_scm_query_translates_to_yscb_business_failure` | `test_sdk_and_registry.py::TestGrammarRegistry` | `[T-06]` | **Add**：驗證非法 `.scm` 語法轉譯為 `YscbError(ErrorCode.BUSINESS_FAILURE)` 而非裸 `tree_sitter.QueryError` |
| `test_l0_treesitter_and_regions.py::TestL0TreeSitterAndRegions.test_python_receiver_deduction_visibility_and_three_hashes` (`L14-90`) | 同檔同類別 | 無 | **Keep** |
| `test_l0_treesitter_and_regions.py::TestL0TreeSitterAndRegions.test_csharp_eof_namespace_overloads_and_cpp_out_of_line_visibility` (`L92-167`) | 同檔同類別 | 無 | **Keep** |
| `test_l0_treesitter_and_regions.py::TestL0TreeSitterAndRegions.test_markdown_dual_layer_regions_and_fence_inline_reparse` (`L169-260`) | 同檔同類別 | 無 | **Keep** |
| `test_l0_treesitter_and_regions.py::TestL0TreeSitterAndRegions.test_cpp_prototypes_ts_js_parity_python_hoist_and_implements_edges` (`L262-377`) | 同檔同類別 | 無 | **Keep** |
| `test_l0_treesitter_and_regions.py::TestL0TreeSitterAndRegions.test_csharp_enum_member_extraction` (`L379-448`) | 同檔同類別 | 無 | **Keep** |
| `test_l0_treesitter_and_regions.py::TestL0TreeSitterAndRegions.test_python_module_constants_pep257_docs_and_pep695_type_aliases` (`L450-486`) | 同檔同類別 | 無 | **Keep** |
| `test_l0_treesitter_and_regions.py::TestL0TreeSitterAndRegions.test_ts_inline_type_mixed_imports_csharp_using_and_multiline_doc_chain` (`L488-544`) | 同檔同類別 | 無 | **Keep** |
| `test_l0_treesitter_and_regions.py::TestL0HashingAndRegionCacheLogical.test_cst_semantic_hash_parity_and_single_pass_arg_count` (`L519-608`) | 同檔同類別 | `[T-01]` | **Keep & Tighten**：移除 `L606` `if expr.lower() in ("f", "foo"):` 條件護欄，改為無條件命中斷言 |
| `test_l0_treesitter_and_regions.py::TestL0HashingAndRegionCacheLogical.test_region_cache_extension_isolation_and_concurrent_eviction` (`L610-675`) | 同檔同類別 | 無 | **Keep** |
| *(新增)* `ET-AST-01b` & `ET-AST-03b`：`test_malformed_source_syntax_recovery_and_l0_cache_invalidation` | `test_l0_treesitter_and_regions.py::TestL0HashingAndRegionCacheLogical` | `[T-06]` | **Add**：驗證殘缺 CST `ERROR` 節點不崩潰、單檔非法 `.scm` 寫入 `errors` 不阻斷同批其他檔案，且 `L0Service.clear_caches()` 與 `.regions.scm` 內容雜湊正確使快取失效 |
| `test_l0_custom_outline_slicer.py::TestL0CustomParsersOutlineAndSlicer.test_html_css_spice_and_markdown_refiner` (`L13-93`) | 同檔同類別 | 無 | **Keep** |
| `test_l0_custom_outline_slicer.py::TestL0CustomParsersOutlineAndSlicer.test_outline_filters_and_skeleton_true_line_numbers` (`L95-179`) | 同檔同類別 | 無 | **Keep** |
| `test_l0_custom_outline_slicer.py::TestL0CustomParsersOutlineAndSlicer.test_dotfile_markdown_section_headingless_multiline_skeleton_and_overloads` (`L181-346`) | 同檔同類別 | 無 | **Keep** |
| `test_l0_custom_outline_slicer.py::TestL0CustomParsersOutlineAndSlicer.test_parenthesized_section_selector_and_docstring_only_skeleton` (`L348-402`) | 同檔新類別 `TestL0CustomSlicerLogical(LogicalTestFixture)` | `[T-02]` | **Re-base Fixture**：零沙盒 I/O，改繼承 `LogicalTestFixture` 消除重型沙盒開銷 |
| `test_l0_custom_outline_slicer.py::TestL0CustomParsersOutlineAndSlicer.test_balanced_sig_param_extraction_and_non_lf_custom_parser_offsets` (`L405-493`) | 同檔新類別 `TestL0CustomSlicerLogical(LogicalTestFixture)` | `[T-02]` | **Re-base Fixture**：零沙盒 I/O，改繼承 `LogicalTestFixture` |
| *(新增)* `ET-AST-04a`：`test_slice_missing_part_slot_returns_item_error` | `test_l0_custom_outline_slicer.py::TestL0CustomSlicerLogical` | `[T-06]` | **Add**：驗證對無 `return_type` 槽位之 `class` 切片回傳結構化項目錯誤且 `exit_code() == 1` |
| `test_l1_linker.py::TestLinker4PassLogical` 全部 6 支方法（`test_cyclic_inheritance_barrel_and_partial_folding` `L58-123`、`test_generics_rel_init_2hop_wildcard_barrel_and_cpp_dir_pair` `L125-234`、`test_non_barrel_facade_reexport_and_inherited_partial_field_calls` `L236-324`、`test_named_type_member_priority_and_multi_segment_chains` `L326-399`、`test_barrel_imports_body_only_parity_bare_includes_and_url_encoded_md` `L401-493`、`test_large_scale_csharp_like_linker_and_cancellation` `L495-549`） | 同檔同類別 | 無 | **Keep（全 6 支原樣保留）** |
| `test_l1_store_and_sync.py::_SqliteMemTx` / `_init_mem_db` (`L73-115`) | 遷至 `_ast_space_helper.py` | `[T-02]` | **Hoist Helper**：供 `test_l1_store_and_sync.py` 與 `test_l1_queries_and_cli.py` 共用 |
| `test_l1_store_and_sync.py::TestL1StoreAndPlannerLogical` 全部 11 支方法（`test_v4_schema_and_secondary_index_drop_recreate_parity` `L121`、`test_store_storage_corrupt_adds_remediation_hint` `L148`、`test_is_pure_non_code_delta_over_500_files_chunking` `L158`、`test_space_key_glob_metachar_escaping_and_unmatched_ref_over_64` `L185`、`test_body_only_context_over_1000_symbols_and_outgoing_edges` `L235`、`test_body_only_context_resolves_imported_field_type_chain_and_bare_md_links` `L309`、`test_edge_fingerprint_config_hash_and_config_drift_ready_guard` `L381`、`test_non_code_referrers_and_subset_clean_relink` `L471`、`test_sync_skip_scan_cancel_and_atomic_watermark_order` `L561`、`test_sync_phase_helpers_delta_body_only_and_non_code_fast_boundaries` `L644`、`test_bg_sync_ignores_untracked_spaces_and_delegates_serialized_exec` `L796`） | 同檔同類別 | `[T-02]` | **Keep & Deduplicate Doubles**：全 11 支保留，將 `L422, 593, 678, 821` 內嵌 `_FakeSpaces`/`_FakeCtx`/`_FakeDb` 改用 `_ast_space_helper` 共用替身，並同步更新 `store_schema`/`store_codec`/`space_status` 匯入路徑 |
| `test_l1_store_and_sync.py::TestL1SyncWorkspace.test_body_only_contract_relink_healing_and_rebuild_parity` (`L863-945`) | 同檔同類別 | `[T-02]` | **Method-Merge**：吸收 `test_e2e:408-440` 之多檔單點修改 `body_only` `rewritten_edge_files <= 1` 預設軌道斷言 |
| `test_l1_store_and_sync.py::TestL1SyncWorkspace.test_csharp_enum_member_parent_id_outline_and_query_nodes` (`L948-994`) | 同檔同類別 | `[T-02]` | **Keep（精簡重複 L0 outline 斷言，聚焦 SQLite `parent_id` 與 L1 `query_nodes`）** |
| `test_l1_store_and_sync.py::TestL1SyncWorkspace.test_body_only_preserves_folded_groups_file_spaces_since_gen_and_config_hash` (`L997-1079`) | 同檔同類別 | `[T-03]` | **Keep & Clean**：移除 `L1056` 過時之 `approval_scope` 參數 |
| `test_l1_store_and_sync.py::TestL1SyncWorkspace.test_sync_and_parse_files_emit_ordered_throttled_progress` (`L1082-1154`) | 同檔同類別 | 無 | **Keep** |
| `test_l1_store_and_sync.py::TestL1SyncWorkspace.test_catch_up_sync_serialized_preempt_degradation_and_concurrent_reads` (`L1157-1257`) | 同檔同類別 | `[T-02]` | **Keep**（`L1182-1206` 內嵌替身改用 `_ast_space_helper`） |
| `test_l1_store_and_sync.py::TestL1SyncWorkspace.test_non_code_markdown_fast_relink_and_status_cache_parity` (`L1260-1310`) | 同檔同類別 | 無 | **Keep** |
| `test_l1_store_and_sync.py::TestL1SyncWorkspace.test_union_space_clean_and_sync_owned_space_parity` (`L1313-1355`) | 同檔同類別 | `[T-03]` | **Keep & Clean**：移除 `L1330` 過時之 `approval_scope` 參數 |
| *(新增)* `ET-AST-02` & `ET-AST-03a`：`test_corrupted_index_db_clean_recovery_and_default_spaces_subset_status_parity` | `test_l1_store_and_sync.py::TestL1SyncWorkspace` | `[T-06]` | **Add**：寫入亂碼 `index.db` 驗證 `STORAGE_CORRUPT` → `ast.clean` → `ast.sync` 恢復閉環；驗證 `default_spaces=("/a","/b")` 下 `status(spaces=("/a",))` 為 `is_stale=False` 及暖駐 `.scm` 修改 `--rebuild` 生效 |
| `test_l1_queries_and_cli.py::TestL1QueriesAndSelectors.test_partial_merge_ambiguity_polymorphic_and_bare_slice` (`L42-172`) | 同檔同類別 | `[T-05]` | **Keep & Isolate**：補齊 `@requires(TestRequirement.ISOLATED_SANDBOX)` |
| `test_l1_queries_and_cli.py::TestL1CatchupAuditAndClean.test_tristate_catchup_audit_refs_and_clean` (`L180-322`) | 同檔同類別 | `[T-03]` | **Keep & Clean**：移除 `L187` 過時 `approval_scope` 與 `L190-200` 歷史手動刪目錄迴圈 |
| `test_l1_queries_and_cli.py::TestL1CatchupAuditAndClean.test_file_traversal_internal_vis_fn_alias_overload_slice_and_direction_filter` (`L325-454`) | 同檔同類別 | `[T-02]` | **Keep**（移除 `L329-330` 與 `TestParseSelector` 重複之 `parse_selector` 斷言） |
| `test_l1_queries_and_cli.py::TestL1CatchupAuditAndClean` 其餘 3 支方法（`test_cold_large_dirty_nonblocking_returns_stale_until_explicit_sync` `L457`、`test_cli_ux_like_escape_bare_name_progressive_disclosure_and_invalid_space` `L537`、`test_outline_folding_find_bottom_up_collapse_and_refs_imports_type_expr` `L658`） | 同檔同類別 | 無 | **Keep（全 3 支原樣保留）** |
| `test_l1_queries_and_cli.py::TestL1QueryAndGrepLogical` 全部 6 支方法（`test_traverse_and_query_nodes_over_1000_symbols_chunking` `L785`、`test_polymorphic_bfs_unresolved_pushdown_and_literal_bracket_selector` `L879`、`test_grep_bytes_fast_path_and_multi_space_same_rel_parity` `L972`、`test_grep_cache_vfs_generation_racy_clean_binary_and_fallback` `L1045`、`test_grep_cache_state_overwrite_eviction_max_files_and_drift_recovery` `L1176`、`test_grep_stage_helpers_collect_cached_read_and_scan_boundaries` `L1257`） | 同檔同類別 | `[T-02]` | **Keep & Deduplicate Doubles**：全 6 支保留，`L794-851` 與 `L886-942` 改複用 `_ast_space_helper.init_ast_mem_db()` / `SqliteMemTx`，吸收 `test_sdk_and_registry:213` 之 `_apply_ordinal_and_params` 測試 |
| *(新增)* `ET-AST-04b`：`test_negative_grep_limit_out_of_range_ordinal_and_partial_space_access_denied` | `test_l1_queries_and_cli.py::TestL1QueryAndGrepLogical` | `[T-06]` | **Add**：驗證 `GrepInput(limit=-1)` 拋出 `CODEC_VALIDATION_FAILED`、越界 `Foo#99` 回傳 `NOT_FOUND`、多空間批次單一空間 `ACCESS_DENIED` 自動逐空間降級 |
| `test_e2e_scenarios_and_extensions.py::TestAstConstitutionalAudit.test_zero_shadowing_zero_lang_branching_and_docs_present` (`L62-112`) | 同檔同類別 | `[T-01]`, `[T-02]` | **Keep & Tighten**：移除 `L95` `if core_contrib_path.exists():` 改為硬斷言；移除 `L101` 重複 `parse_selector`；配合 `[P0-03]` 支援掃描 `sdk/*.py` |
| `test_e2e_scenarios_and_extensions.py::TestExternalExtensionParityAndContracts.test_compiled_contracts_and_external_donor_parity` (`L118-302`) | 同檔同類別 | `[T-05]` | **Keep & Isolate**：補齊 `@requires(TestRequirement.ISOLATED_SANDBOX)` 防 `.modules/extdonor` 外洩至共享沙盒 |
| `test_e2e_scenarios_and_extensions.py::TestCli13SubcommandsAndBodyOnlyE2E.test_cli_13_subcommands_json_purity_and_exit_codes` (`L313-404`) | 同檔同類別 | 無 | **Keep**（唯一真實子行程 13 CLI E2E 冒煙測試） |
| `test_e2e_scenarios_and_extensions.py::TestCli13SubcommandsAndBodyOnlyE2E.test_body_only_40_files_fast_path_benchmark` (`L408-440`) | 併入 `test_l1_store_and_sync.py::TestL1SyncWorkspace.test_body_only_contract_relink_healing_and_rebuild_parity` | `[T-01]`, `[T-02]` | **Method-Merge**：非子行程 CLI 測試卻誤掛 `@e2e_test` 且含 `elapsed_ms >= 0.0` 空洞斷言，併入預設軌道同步測試後自 E2E 移除 |

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. **整體架構體質與隔離合規性**：`yscb/source/ast/`（30 支生產 `.py` 檔 + 6 支清單／貢獻／組態檔 + 8 支測試 `.py` 檔）在 Tier-1 `venv_group: "ast"` 隔離、100% 純 `core.surface.sdk(.advanced)` 匯入、零宿主裸檔案／裸 `sqlite3` 旁路、零標準庫 `import ast` 遮蔽、零語言分支驅動與四層 `ast:db` 讀寫鎖定設計上 **100% 合規（Pass）**；且 `linker.py`、`treesitter_driver.py`、`grep_service.py`、`store*.py`、`graph_traversal.py` 與 `sync_engine.py` 寫入管線皆命中 `S6`「三不拆閘門」，嚴禁按行數強拆。
  2. **生產程式碼量化診斷總計（`[P0]`: `4` / `[P1]`: `7` / `[P2]`: `3`）**：
     - **`[P0]`（4 項）**：修復 `collect_status_stats` 於子集 `-s` 下以 `target_spaces` 重算組態雜湊導致假陽性 `is_stale=True` 與雙重計算之缺陷（`[P0-01]`）；補齊暖駐 Daemon 下 `L0Service._query_cache` / `_region_cache` 的 `--rebuild` 清理閉環、`.regions.scm` 查詢雜湊鍵與 `tree_sitter.QueryError -> YscbError(BUSINESS_FAILURE)` 轉譯（`[P0-02]`）；在 Core 2.0 原生支援之 `sdk/` 純契約套件邊界內將 `sdk.py`（`1,557L`）正交拆分為 `sdk/{__init__.py, contracts.py, selector.py, render.py}`（`[P0-03]`）；將零鎖唯讀空間狀態與組態雜湊探針自 `sync_engine.py` 抽離為 `space_status.py`，切斷唯讀查詢對寫入／連結引擎之反向耦合（`[P0-04]`）。
     - **`[P1]`（7 項）與 `[P2]`（3 項）**：在 `[Mode A]` 雙重驗證保護下拔除 `sdk.py::MemberCategoryFilter`、`store.py` 12 項殘留 `Mode B` 轉匯出、`slicer._matches_outline_filters` 2 行殼與 `grammar_registry.py` 0 命中全域雙軌快取（`[P1-01]`、`[P1-02]`）；收斂跨 4 檔 5 處無鎖 FIFO 淘汰迴圈與 6 組重複輔助骨架（`[P1-02]`、`[P1-03]`）；以 `S1`/`S4` 拆解 `200–315L` 巨型高巢狀函式並以 `S5` 不可變 `dataclass` 消除 `7–13` 參數簽名與無名 6 元 Tuple（`[P1-04]`–`[P1-07]`）；具名化魔法截斷常數並同步 `README.md` `core >=2.0.1.0` 版本描述（`[P2-01]`–`[P2-03]`）。
  3. **測試套件審計總計（8 支檔案：`Keep: 8` / `Merge: 0` / `Delete: 0`，涵蓋 16 類別 63 支現有方法）**：檔案級已 100% 符合 1:1 子系統歸屬且 `[T-04]` 零反向跨層耦合；後續應執行方法與替身級淨化——收緊 3 處 `[T-01]` 條件／空洞斷言、將 8 處重複記憶體 SQLite／Fake 替身上提至 `_ast_space_helper.py`、將 2 支零 I/O 測試改繼承 `LogicalTestFixture` 並將誤標 `@e2e_test` 之行程內同步測試併回預設軌道（`[T-02]`）、清除 3 處過時 `approval_scope`（`[T-03]`）、為 3 個突變或依賴沙盒全局組態之類別補齊 `ISOLATED_SANDBOX`（`[T-05]`），並補齊 `ET-AST-01`–`ET-AST-04` 負向防禦案例（`[T-06]`）。
- **後續建議（建議交付軌道）**：
  - 納入全倉審計收斂後之 **`aw.batch`（或單模組 `code.full`）** 正式交付軌道分兩波落地：(1) **Wave 1（`P0` 缺陷修復、快取／例外閉環、`space_status.py` 與 `sdk/` 正交拆分 + `Mode A` 死碼清理）**；(2) **Wave 2（`P1`/`P2` 內部 `S1`/`S3`/`S4`/`S5` 結構重構 + 測試替身收斂與 `ET-AST-01..04` 補齊）**。
  - **跨模組熱部署與驗證門檻**：因 `sdk.py -> sdk/` 涉及 `yscb.ast.sdk` 封裝結構調整，落地時須遵循守則執行 `python yscb.py dev check ast --strict` → `python yscb.py dev test ast -j 2` → 同步執行下游契約消費方 `python yscb.py dev test knowledge-db -j 2` 與 `python yscb.py dev test agents-workflow -j 2` → `python yscb.py dev build ast && python yscb.py install ast@build --force` 熱部署閉環，並雙層同步 `docs/ast/{README,DESIGN_NOTES,engine,reference}.md` 與 `yscb/source/ast/README.md`。

- [x] 確認開發者對調研結論與後續方向之拍板
