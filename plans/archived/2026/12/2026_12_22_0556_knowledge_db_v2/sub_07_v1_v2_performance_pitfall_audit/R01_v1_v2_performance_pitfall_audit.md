# 專題調研與分析報告：v1 歷史效能坑點考古與 v2 全棧大倉效能審計 (R01_v1_v2_performance_pitfall_audit.md)

> 調研主題：v1 歷史效能教訓跨棧盤點與 v2 全棧（`core`/`ast`/`knowledge-db`/`agents-workflow`/`dev`）3,000+ 檔大倉效能瓶頸審計  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 調研狀態：Concluded  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心問題**：
  - 於 `sub_06 REV-01` 預熱真實 C# 大倉 `yslib.net @ 7a7e6611`（2,709 檔、38,476 符號、~55k–300k 邊、172 份託管文檔、512 維 ONNX 向量 ~78.8 MB）時，v1 `ast` 與 `knowledge-db` BM25 於秒級完成（BM25 `6.7s`），v2 `ast sync` 卻於單核 90% CPU 卡住 >5 分鐘。
  - 根因追溯暴露 `v2` 單元測試僅涵蓋小型合成語料（如 `ast` 僅測 40 檔 Python），導致多項 **v1 歷經實戰血淚才修補的效能防線** 在 2.0 架構重寫時退化，並引入若干 SQLite / IPC / 輪詢監控新瓶頸。
- **調研目標與範疇**：
  - 由 3 路獨立唯讀子代理分域考古 v1 源碼、註解、`docs/*/DESIGN_NOTES.md` 與 `plans/archived/**`，逐行比對 `core_v2/yscb/source/{core,ast,knowledge-db,agents-workflow,agents-workflow-coding,dev}/`，鎖定 3,000+ 檔 / 40,000+ 符號 / 200+ 託管文檔尺度下之全棧效能隱患並分級收斂（P0 阻塞 / P1 高影響 / P2 長尾優化）。
- **審計總覽**：共檢出 **14 項 P0 關鍵阻塞**（`core` 5、`ast` 3、`knowledge-db` 6）、**18 項 P1 高影響瓶頸**（`core` 2、`ast` 8、`knowledge-db` 5、`aw` 2、`dev` 1）與 **20 項 P2 中度優化**。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

### 2.1 v1 歷史效能教訓對標總表（避免 v2 重踩舊坑）

| 模組 | v1 歷史效能坑與實證來源 | v1 實戰解法 | v2 現況 | v2 座標與簡評 |
| :---: | :--- | :--- | :---: | :--- |
| **`core`** | 目錄掃描誤入 `bin`/`obj`/`.git`/`.venv`（`core/DESIGN_NOTES.md` DN-20） | `is_dir_excluded_fast` + 對稱剪枝先於遞迴 | Scanner 升級 / **Watcher 退化** | `space/registry.py:1166` 已剪枝；但 `fs/watcher.py:25-44` 未排除 `bin`/`obj`/`.vs`/`packages` 且無視 `SpaceSpec.exclude` |
| **`core`** | OS 事件監聽 vs 輪詢（`server/space_watcher.py`、`core/space/watcher.py`） | OS 原生 `watchdog` + 500ms 防抖 + clean 旁路 | **`[REGRESSED]`** | `fs/watcher.py:173-527` + `daemon/service.py:194-198` 以 1.0s 週期全倉 `lstat`+`safe_realpath` 輪詢，且開機同步阻塞 `daemon.json` |
| **`core`** | 大倉雜湊與跨空間重複 `scandir`（`2026_11_08_1405` Pillar 1） | Blake2b 稀疏抽樣 + `batch_walk_session` 共用快取 | 算法升級 / **系統呼叫退化** | `space/hasher.py:46,80,95` 每檔重跑 2~3 次根至葉 `has_symlink_raw_path`；`system_groups.py:140-156` 無跨空間 `scandir`/hash 共用 |
| **`core`** | 狀態 $O(1)$ 與零寫入游標（DN-21） | 摘要快取 + 零異動短路 | 狀態升級 / **局部退化** | `scanner.py:495-503` 零異動仍重算 Merkle；`:778-806` `_patch_paths_locked` 先載入全空間 N 列；`registry.py:1940` `iter_files` 全檔雜湊 |
| **`core`** | Daemon 64KB Pipe 死鎖、RSS 膨脹與冷啟動（DN-11、`2026_11_10_0055`） | PEP 562 懶載入、記憶體水位監控、前景讓位 | **`[FIXED_OR_UPGRADED]`** + **新 P0 風險** | TCP `MultiplexedChannel`、`_GroupMemoryHealthMonitor` 均到位；但新增 `worker_pool.py:1879` 每次 RPC 雙倍 SHA-256、`channel.py` 12~15× 遞迴 JSON 驗證與 `database.py` `cached_statements=0` |
| **`ast`** | 未解析點分隔邊 $O(E \cdot S)$ 掃描（v1 `linker.py:125,160-175`，`ae1ae70`） | 預建 `_by_module_suffix` / `_by_fqn` $O(1)$ 表 | **`[REGRESSED]`** | `ast_engine/linker.py:722-725` 逐邊線性掃描 38k `idx.sym_by_id.values()`（直接導致 `yslib.net` 卡死） |
| **`ast`** | 外部 `using`/相對匯入 $O(F \log F)$ 掃描（v1 `linker.py:1056-1197`，`ae1ae70`） | `_get_suffix_map` + `_probe_cache` + C# 命名空間表 | **`[REGRESSED]`** | `linker.py:282-284,310-316,338-344` 每條外部 `using` 重複兩次排序全檔並掃描全副檔名 |
| **`ast`** | 同函式重複呼叫重跑 4 層連結（v1 `linker.py:2395-2435`，`ae1ae70`） | `file_call_cache` 單檔記憶化 | **`[REGRESSED]`** | `linker.py:745-763` 無單檔快取 + 無效 C# 空 wildcard 迴圈（放大 5~15×） |
| **`ast`** | 繼承環、BFS 遍歷與協作取消（DN-AST-06、`graph.py:218`、`7e220ce`） | `deque` + `visited` 去重 + 每 16 檔 `check_task_cancelled` | **`[REGRESSED]`** | `linker.py:497` `list.pop(0)` 未快取 MRO、`:551` 計算無用 `compile_dag`、`:772` 零取消點；`engine.py:502` `WITH RECURSIVE UNION` 按 `(id,depth)` 重複展開且參數未分塊 |
| **`ast`** | 單次解析、Win `ProcessPool` 死鎖、非碼檔過濾、C# `partial` 膨脹（DN-AST-02/08/11） | 停用 Win `ProcessPool`、預先濾副檔名、雙層表 | **`[FIXED_OR_UPGRADED]`** | SQLite WAL + `folded_groups` + `_is_indexed_path` 均升級；惟缺 `idx_folded_file` 與新引入 `hashing.py:117` 迴圈內百萬次 `import tree_sitter` |
| **`kdb`** | ONNX 執行緒鎖死與 Gzip-6 CPU 燃燒（DN-02） | 執行緒上限 `min(4, cpu//2)` + 5ms 讓位 + 原始 float32 | **`[FIXED_OR_UPGRADED]`** | 完整承襲執行緒上限、5ms 讓位與 SQLite 原始 float32 BLOB |
| **`kdb`** | 單次解析共享（DN-30：`ast -> kdb` 零重複解析） | 直接消費 `ASTSnapshot` | **`[REGRESSED]`** | `sync/coordinator.py:554` 跑完 `ast.sync` 後，`:262-322` 再將全部 2,709 檔讀進 `live_texts` 並呼叫 `AST_PARSE_FILES_REF` 重複解析第 2 遍 |
| **`kdb`** | 穩態查詢 `<20ms` 與 $O(1)$ `status`（DN-04/05/31） | 記憶體快取 `VectorIndex` + `unified.meta.json` | **`[REGRESSED]`** | 每次 `search` 觸發 2,709 次 `resolve_uri` RPC + 強制 `ast.sync` + 4× 全掃 79MB `symbol_vectors` / 500k `postings` + 載入整張 79MB 向量表並重算 norm |
| **`kdb`** | 兩段背景讓位續跑、10 符號探針與 `np.argpartition`（DN-10、`embedding.py:674`） | 讓位後自動續跑、預正規化 `np.dot` + `argpartition` | **`[REGRESSED]`** | `coordinator.py:389` 讓位後無排程永不續跑；`:343` 冷探針前先全載 38k 符號；`embedding/service.py:85` 重算 19.7M 浮點 norm + `scored.sort()` |
| **`kdb`** | 分詞器 `@lru_cache` 與詞典展開快取（`2026_08_31_0533`） | `@lru_cache(8192)` + 整數 CJK 範圍判斷 + 展開快取 | **`[REGRESSED]`** | `lexical/tokenizer.py:48` 缺 `@lru_cache` 與正則判 CJK；`module_entry.py:194` 每次查詢重載重建 `LexiconIndex` |
| **`aw`/`dev`** | `aw release` 零 I/O 短路（DN-AW-04）與 `dev test` 零拷貝 `.venv`（DN-DEV-02） | `source_sha1_cache` 短路；Junction/Symlink 投影 | **`[REGRESSED]`** | `releaser.py:187` 零短路；`plan_engine.py:766` 每次 `plan check` 重跑全 `[x]` 步階 Tier-1 AST；`sandbox_provisioner.py:83,424` 逐檔雙 `fsync` + 逐 Worker `EnvBuilder` 複製 |


---

### 2.2 全棧 P0 關鍵阻塞清單（14 項 — 總遷移與大倉預熱前必修）

#### A. `core` 2.0 基礎乘數層（5 項 — 影響全生態所有模組）

| ID | 精確座標（`core_v2/yscb/source/core/...`） | 根因與 `yslib.net` 尺度代價 | 零語意變更修復處方 |
| :---: | :--- | :--- | :--- |
| **CORE-P0-1** | `core/execution/runtime/worker_pool.py:509-535, 853, 1599, 1879-1884` | **每次熱派發 RPC 雙倍全模組 SHA-256 + 100% 快路徑失手**：`:1879` 每次 RPC 前全模組 SHA-256 雜湊且漏傳 `sdk_catalog`（spawn `:853` 有傳），導致具依賴模組（如 `kdb -> ast`）100% 指紋不符、進鎖再雜湊第 2 遍。 | 熱路徑改以 `ModulesWatcher` / `_group_epochs` 做 $O(1)$ 無鎖查表；僅於 spawn 與明確 reload/模組變更時計算指紋並統一傳入 `sdk_catalog`。 |
| **CORE-P0-2** | `core/execution/rpc/channel.py:49, 140-154, 182-186, 293, 472`、`runtime/wire.py:306-310`、`foundation/primitives.py:1214-1244` | **大封包 12~15× 遞迴 JSON 驗證與深拷貝放大**：Worker → Daemon → Client 往返 38k 符號（15~30 MB）觸發十餘次 Python 層遞迴深拷貝與逐字串 `.encode("utf-8")`，易撞 64 MiB 幀限或 15s 寫入超時。 | 內部可信幀走既有 `_frame_from_trusted_wire`；免除重複 `validate_wire_json_object`；Daemon 路由中轉直傳原始 JSON 位元組不重編解碼；大結果集強制分塊。 |
| **CORE-P0-3** | `core/filesystem/fs/watcher.py:25-44, 55-76, 173-527`、`execution/daemon/service.py:194-198, 1491-1495` | **1 Hz 全倉輪詢漏剪 `bin`/`obj`/`.gitignore` 且阻塞 Daemon 啟動**：預設忽略清單漏掉 `.NET`/`Unity`/IDE 產物目錄並無視 `SpaceSpec.exclude`，每秒 10k~30k 次系統呼叫，且開機同步全掃後才發布 `daemon.json`。 | 補齊 `bin`/`obj`/`.vs`/`packages`/`Library`/`Temp`/`Logs`/`artifacts`/`.idea` 並注入 `SpaceRegistry` 編譯剪枝器；POSIX 改用零系統呼叫 `entry.is_symlink()`；初始掃描移出 `daemon.json` 發布前（或採 SQLite 快照種子）；輪詢間隔調升並閒置退避。 |
| **CORE-P0-4** | `core/filesystem/storage/database.py:276-298, 433-493, 1303-1314, 1379` | **SQLite `cached_statements=0`、2MB 預設快取、逐次 `sqlite_master` 掃描與逐欄 UTF-8 重編碼**：每筆查詢重編譯 SQL、每輪快照掃目錄表、每行文字欄皆重跑 `val.encode("utf-8")`（38k 列 = 380k 廢棄 `bytes`）。 | 恢復 `cached_statements=128`；設定 `PRAGMA cache_size=-32768`（32MB）；依 `PRAGMA schema_version` 快取虛擬表檢查；僅於 DDL 觸發時驗證內部物件；讀取信任 SQLite UTF-8 文本移除逐欄重編碼。 |
| **CORE-P0-5** | `core/filesystem/space/hasher.py:46, 80, 95`、`fs/atomic.py:124-184` | **`has_symlink_raw_path` 每檔 2~3 次全路徑祖先走訪**：已由上層驗證父目錄後仍對每檔重跑根至葉 `lstat` + `safe_realpath`（2,709 檔浪費 54k~81k 系統呼叫）。 | 由 `_walk_own_entries`/`SpaceScanner` 傳入 `trusted_parent_verified=True`，POSIX 倚賴 `O_NOFOLLOW`+`fstat`，Win 僅驗葉節點 `is_symlink_or_reparse`。 |

#### B. `ast` 2.0 符號連結層（3 項 — 直接導致 45 分鐘卡死）

| ID | 精確座標（`core_v2/yscb/source/ast/...`） | 根因與 `yslib.net` 尺度代價 | 零語意變更修復處方 |
| :---: | :--- | :--- | :--- |
| **AST-P0-1** | `ast_engine/linker.py:722-725` | **Pass 4 Tier 4 未解析點分隔邊 $O(E \times S)$ 全表掃描**：每條 BCL／外部點呼叫掃描 38,476 符號（~$6 \times 10^9$ 次迭代，耗時 **10~35 分鐘**）。 | 於 `_build_workspace_index` 預建 `syms_by_dot_suffix` / `syms_by_cpp_suffix` $O(1)$ 倒排索引（建表 `<50ms`，查表降至 `<20ms`）。 |
| **AST-P0-2** | `ast_engine/linker.py:282-284, 310-316, 338-344` | **Pass 2 `_resolve_module_file` 每條外部 `using` 雙次全檔排序與副檔名掃描**：$O(I_{\text{ext}} \cdot F \log F)$（耗時 **2~8 分鐘**）。 | 於 `_build_workspace_index` 單次排序預建 `file_suffix_map` 並記憶化 `_resolve_module_file`（維持完全相同字典序平手規則，降至 `<50ms`）。 |
| **AST-P0-3** | `ast_engine/linker.py:745-763, 703-716, 472-482` | **缺單檔 `call_cache` + C# 空 wildcard 迴圈 + 未快取 `_enclosing_type_id`**：同函式重複呼叫放大 **5~15×**，每條 miss 遍歷 10~20 個空 `using System.*`。 | 恢復單檔 `call_cache[(source_id, kind, target_expr, arg_count)]`；預過濾非空 `active_wildcards` 並按名建表；快取 `_enclosing_type_id`。 |

#### C. `knowledge-db` 2.0 檢索、同步與治理層（6 項 — 單次查詢 5s+ / `docs check` 40s+）

| ID | 精確座標（`core_v2/yscb/source/knowledge-db/...`） | 根因與 `yslib.net` 尺度代價 | 零語意變更修復處方 |
| :---: | :--- | :--- | :--- |
| **KDB-P0-1** | `store/repository.py:531-583`、`embedding/service.py:85-120`、`retrieval/engine.py:154-164` | **每次查詢全載 78.8MB 向量表 + 重算 19.7M 浮點 norm + Python 38k 排序**：每次 `search` 讀全表 18 欄、建立 38k 完整 DTO、`np.vstack` 再拷貝 78.8MB、重算已正規化之 norm、做 $O(N \log N)$ 排序（**1.5~4.5s + 230MB 尖峰 RAM / 次**）。 | 以 `(committed_gen, model_name)` 在模組快取連續 `(N, dim)` L2-normalized `float32` 矩陣與輕量濾鏡元資料；刪除冗餘 `np.linalg.norm`；改用 $O(N)$ `np.argpartition`；僅對 Top-K 勝出 ID 回庫撈完整列與 `file_spaces`。 |
| **KDB-P0-2** | `sync/coordinator.py:472-493, 557, 591-603`、`retrieval/engine.py:106` | **穩態零異動搜尋風暴（2,709 次 `resolve_uri` RPC + 強制 `ast.sync` 全倉磁碟掃描）**：每次 `search` 無條件跑 `list_files` + 2,709 次逐檔 `resolve_uri` RPC + `AST_QUERY_NODES_REF(sync=True)`（**浪費 2~6s / 次**）。 | `sync_workspace` 入口加 $O(1)$ 水位快路徑（`space_gen`、`acked_ast_gen`、`cfg_hash` 皆對齊直接 `<2ms` 返回）；有增量時僅對實際 `live_dirty` 檔解析 URI，且傳 `sync=False`。 |
| **KDB-P0-3** | `store/repository.py:165-287, 396-416`、`store/schema.py:60-81` | **500k~800k 筆逐列 `tx.execute()` + `WITHOUT ROWID` 次級索引寫放大**：全量建置耗時 **15~45s+** 且 `idx_postings_symbol` 重複儲存複合主鍵。 | 全面改用 `tx.executemany()`；`full_rebuild` 略過逐檔 purge 並改單次預載向量重用表；優化 `postings` 索引佈局（整數 `symbol_rowid` 或建庫後建次索引）。 |
| **KDB-P0-4** | `sync/coordinator.py:262-322, 554` | **DN-30 退化：全倉雙重 Tree-sitter 解析 + 全倉源碼同時駐留 `live_texts`**：`ast.sync` 解析完 2,709 檔後，`kdb` 再單執行緒重讀並重解析全部 2,709 檔（**多花 10~25s + 150MB 尖峰 RAM**）。 | 改於 256 檔分塊迴圈內串流讀檔並即時釋放；進階方案由 `ast` L1 直接消費 `start_byte`/`end_byte`/`detail_json`（或補持久化 `doc_span`）徹底消除第 2 次 Tree-sitter 解析。 |
| **KDB-P0-5** | `governance/checker.py:131-145, 182-255, 469-515` | **`kdb docs check` 對 172 份文檔發射 500~2,000+ 次 N+1 `AST` RPC**（且每次觸發 `ast._read_space_dirty_counts()`）：單次 `docs check` 耗時 **10~40s+**，直接拖慢 `aw plan check`（`gate_sync_docs`）。 | 先收集全倉引用檔案與型別，以 256 檔批次呼叫 `AST_QUERY_NODES_REF`（或直查 `kdb` 本機 SQLite `symbols` 表，0 RPC）與批次 `AST_TRAVERSE_EDGES_REF`；快取 `_vfs_exists_safe`；`gate_sync_docs` 加 `last_docs_check_gen == ast_gen` 短路。 |
| **KDB-P0-6** | `store/repository.py:104-126`、`store/schema.py:71-81`、`sync/coordinator.py:444-461` | **偽 $O(1)$ `read_summary()` 全掃 500k postings + 78.8MB `symbol_vectors`（無 `model_name` 前導索引）**：單次 `search` 呼叫 4×，50ms 等待迴圈最高呼叫 60×（**浪費 0.6~2.4s / 查**）。 | 新增純讀 `_yscb_watermarks` 之 `read_watermarks()`（`<0.1ms`）；以 `terms(term PK, df)` 或水位計數器讓 `read_summary()` 真 $O(1)$；新增覆蓋索引 `idx_vectors_model ON symbol_vectors(model_name, symbol_id, text_hash, dim)`。 |


---

### 2.3 全棧 P1 高影響瓶頸與 SQLite 懸崖清單（18 項）

| 模組 | ID | 精確座標 | 瓶頸／崩潰風險摘要 | 修復重點 |
| :---: | :---: | :--- | :--- | :--- |
| **`core`** | **CORE-P1-1** | `space/scanner.py:495-503, 778-806`、`system_groups.py:140-156` | 零異動重算 Merkle、`_patch_paths_locked` 先載入全空間 N 列再檢查交集、無跨空間 `batch_scan_session` | 零異動復用 `prev_snap.merkle_root`；先濾路徑交集並改索引查表；補跨空間共用快取 |
| **`core`** | **CORE-P1-2** | `space/registry.py:1940-1987`、`space_sync.py:395-404` | `iter_files` 僅為列路徑卻對全空間 100MB 跑 Blake2b 內容雜湊 | 新增純 stat 之 `iter_raw_files` 供 `sync_gitignore_and_readonly` 與 `core.space.files` 選用 |
| **`ast`** | **AST-P1-1** | `linker.py:551, 846`、`engine.py:352-370`（`core/foundation/dag.py:438`） | **無用 $O(V(V+E))$ `compile_dag` 傳遞閉包**：Pass 3 算完 `hierarchy.dag` 從未讀取（`body_only` 也跑！）；`ast callees` 每次全表掃 300k 邊再跑全倉 `compile_dag` | 刪除 Pass 3 無用 `compile_dag`；`_expand_polymorphic_overrides` 改局部遞迴查詢 + 繼承邊局部索引 |
| **`ast`** | **AST-P1-2** | `linker.py:497-508, 587-600` | 未快取 `list.pop(0)` MRO BFS + 逐子節點線性掃描（3~15s） | 改 `collections.deque` + 按 `type_id` 記憶化 MRO + 預建 `(parent_id, name)` 查表 |
| **`ast`** | **AST-P1-3** | `hashing.py:117, 131-165`、`treesitter_driver.py:368, 751` | 每檔重走 CST 4~6× 做語意雜湊，且 **`_is_docstring_expr_stmt` 於每個 CST 節點執行 `import tree_sitter`**（百萬次，5~20s） | 模組頂層單次懶匯入 `tree_sitter`；單次遍歷建立葉 Token 串流並以 `bisect` 切片雜湊 |
| **`ast`** | **AST-P1-4** | `store.py:970-1046` | `load_body_only_context` 16 跳迴圈內 N+1 SQL + `name IN (...)` 無分塊撞 **SQLite 999 參數崩潰懸崖** | 所有 `IN (...)` 分塊 $\le 500$；去重 `ft_short` 並限定 `kind IN (_TYPE_KINDS)` 批次查詢 |
| **`ast`** | **AST-P1-5** | `store.py:65-145, 624, 711-775, 845-875` | 缺 `idx_folded_file`（每次 `outline` 全掃）與 `idx_sym_file_byte`；單檔 `contract_relink` 雙次對 300k 邊做 JSON+SHA-256（4~12s） | `files` 增 `edges_hash` 免重載 300k 邊；冷建略過 `edge_fingerprint`/DELETE；補齊兩個索引 |
| **`ast`** | **AST-P1-6** | `engine.py:502-577` | `WITH RECURSIVE ... UNION` 按 `(sym_id, depth)` 重複展開環/菱形節點，且 `IN (...)` 參數可達 4,000 撞 **SQLite 崩潰懸崖** | 改 Python 分跳 BFS（每跳 `visited` 去重 + 500 參數分塊），達 `eff_limit` 即停 |
| **`ast`** | **AST-P1-7** | `engine.py:232-271` | `traverse --status-filter unresolved` 拉取全部 40k 符號做 `json.loads` 與全掃 `import_bindings`（2~6s） | 條件下推至 SQL（`idx_imp_target_file`、`detail_json LIKE` 前置過濾） |
| **`ast`** | **AST-P1-8** | `linker.py:772-786, 800-883` | 4-Pass 連結器零 `cancel_token` 檢查（退化自 v1 `7e220ce`），無法被 `PREEMPT` 或 `Ctrl+C` 中斷 | 傳入 `cancel_token`，於 Pass 間及每 16~32 檔輪詢 `raise_if_cancelled()` |
| **`kdb`** | **KDB-P1-1** | `retrieval/engine.py:181-188` | 對全部未截斷 `ranked_groups`（達 1,000 檔）預發 `resolve_uri` RPC，甚至在用不到的 `simple` 視圖亦執行（150~500ms） | 延後至 `format_groups` 截斷後（$\le 15$ 檔）且僅於 `preview`/`detail`/`file_uri` 解析 |
| **`kdb`** | **KDB-P1-2** | `sync/coordinator.py:343-396`、`store/repository.py:350-375` | **Stage 2 讓位後無續跑機制導致永久降級 BM25**；冷探針前 `limit=0` 先載並排序全部 38k 完整列 | 讓位後補排程／短鎖續跑；冷探針改精簡欄位查詢 + `limit=11` |
| **`kdb`** | **KDB-P1-3** | `store/repository.py:446-529`、`lexical/bm25.py:72-151` | BM25 SQL 使用 `lower(...)`/`LIKE` 使 `idx_symbols_filter` 失效；評分前先水合 5k~15k 完整列（含 `members_text`/`docstring`） | 儲存正規化小寫欄 + `file_ext` 索引；BM25 僅查計分欄，Top-K 後再水合完整列並外提常數 |
| **`kdb`** | **KDB-P1-4** | `embedding/service.py:354-374`、`store/repository.py:396-416` | `embed_texts` 純 Python 轉 tuple 正規化 19.7M 浮點；38k 向量拆為 1,203 筆獨立 SQLite 寫入事務 | 改 numpy 向量化正規化 + `tobytes()`；每 4~8 批（128~256 列）或 1.5s 以 `executemany` 批次提交 |
| **`kdb`** | **KDB-P1-5** | `module_entry.py:203-229`、`embedding/service.py:327-343` | `search` 無鎖併發執行寫事務恐與 `bg_sync_exec` 互撞；`_ensure_loaded_offline` 無 `RLock` 恐並發重複載入多個 150MB ONNX | `_ensure_loaded_offline` 加 `RLock`；`search` 穩態無鎖唯讀，僅真實需 JIT 寫入時單飛串行 |
| **`aw`** | **AW-P1-1** | `releaser.py:187-289`、`compiler.py:926-967`、`dev_validator.py:92, 293` | 退化 v1 DN-AW-04 零 I/O 短路：每次 `aw release`／設定重載均重跑全量編譯與 Tier-1 AST；`dev check` 重複編譯契約 | 恢復 `release_manifest.json` 來源檔 `(mtime_ns, size)` 指紋短路；`dev check` 共用單次編譯結果 |
| **`aw`** | **AW-P1-2** | `plan_engine.py:766-799`、`ast_adapter.py:39-67` | `plan check` 重驗全部歷史 `[x]` 步階並逐檔呼叫 Tier-1 `ast.query_regions`（`P01-05_auto.md` 重複解析 5×） | 單次 `plan check` 內依內容 SHA-256 快取並批次查詢所有獨特 Markdown，歷史過站步階依摘要短路 |
| **`dev`** | **DEV-P1-1** | `sandbox_provisioner.py:83-185, 424-458`、`tester.py:303-370` | 沙盒複製走 `atomic_write_bytes`（逐檔雙 `fsync`）且每個 Worker 重跑 `venv.EnvBuilder(symlinks=False)` 完整複製 Python（15~60s 開銷） | `cache://dev/sandboxes/` 改非原子批量複製；恢復 v1 DN-DEV-02 零拷貝 `.venv` 投影（Junction/Symlink）並並行化 Worker 複製 |

### 2.4 P2 中度優化彙整（20 項 — 可隨波次順手收斂）

- **`core`（3 項）**：`_walk_own_entries`（`registry.py:1143`）POSIX 省 `lstat`；`MultiplexedChannel`（`channel.py:345,1322`）復用 Selector 與有界執行緒池；`_scan_core_module_tree`（`daemon/service.py:766`）改 `(size, mtime_ns)` 快取。
- **`ast`（10 項）**：`ast status` 改持久化計數器與 `find_spec` 探針（`sync_engine.py:115`）；同步省略 3× UTF-8 編解碼（`sync_engine.py:207`）；`_find_enclosing_symbol_id` 與 Markdown 章節查表改 `bisect`（`treesitter_driver.py:399`、`custom_parsers.py:212`）；Pass 1b/2 路徑快取；多目標 `slice_parts` 同檔單次解析；`query_nodes` 條件 `JOIN files`；新增 `max_file_bytes` 大檔防護；`_THREAD_PARSERS` 改實例 `threading.local()`；`_ensure_snapshot_ready` 水位對齊時略過 `spaces.diff()`。
- **`kdb`（5 項）**：`tokenizer.py:48` 補 `@lru_cache(16384)` 與 `isascii()` 快判；`LexiconIndex` 依 mtime 快取與預編譯正則；`StorageOpenOptions` 支援 `cache_size_kib`；`kdb status` 單次 `GROUP BY` 計數；`SearchResultFormatter` 32 檔 mtime 行快取。
- **`aw`/`dev`（2 項）**：`plan search`（`plan_engine.py:1244`）預設不線性讀 2,000+ 封存檔；`dev check`（`checker.py:261,986`）目錄剪枝與快取 `packages_distributions()`。

---

## 3. 結論 (Conclusion)

- **核心結論**：本次跨棧實證審計證明 `sub_06` 在 `yslib.net` 撞出的 `ast` 卡死只是冰山一角——2.0 雖然架構純淨度與隔離性全面超越 1.x，但因單元測試長期停留在數十檔小型語料，共有 **14 項 P0 關鍵阻塞**與 **18 項 P1 高影響瓶頸**（其中過半為 v1 歷史已解之效能防線在 2.0 重寫時漏遷，另一半為 2.0 SQLite/IPC/輪詢新引入之放大效應）。若未先修補即開跑 `sub_06` 或總遷移，不僅大倉預熱受阻，穩態 `kdb search`（5s+）、`kdb docs check`（10~40s）與 Daemon 背景輪詢（1 Hz 掃 `bin`/`obj`）都會顯著退化於 v1。
- **建議分波落地路線（出口 ① 升級實施）**：
  1. **Wave A（解除 `sub_06` 阻塞 — `core` + `ast` P0/核心 P1）**：落地 `CORE-P0-1..5` + `CORE-P1-1..2` 與 `AST-P0-1..3` + `AST-P1-1..8`（含 3,000 檔合成 C# 效能回歸門禁），將 `yslib.net` `ast sync` 壓至秒級、消除熱 RPC 雙重 SHA-256 與 SQLite 999 參數崩潰。
  2. **Wave B（`knowledge-db` 2.0 大倉檢索／建置／治理達標 — `kdb` P0/P1）**：落地 `KDB-P0-1..6` + `KDB-P1-1..5`（補齊 `tokenizer` LRU 與 `LexiconIndex` 快取），將穩態 `kdb search` 壓至 `<30ms`、全量 Stage 1 建置壓至 `2~4s`、172 份 `kdb docs check` 壓至 `<1s`、並修復 Stage 2 讓位續跑。
  3. **Wave C（工具鏈體驗與長尾打磨 — `aw`/`dev` P1 + P2）**：落地 `AW-P1-1..2`、`DEV-P1-1` 與關鍵 P2 項；完成後立即 `/continue sub_06` 完成雙全棧大倉預熱與 A/B 終測。
