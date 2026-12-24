# 效能閉環與 2.0 大修掃蕩實驗日誌 (`experiment_log.md`)

> 計畫名稱：sub_02_v2_hardening_and_perf_loop  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_23_1716_yscb_v2_quant_eval_platform  
> 狀態：Completed  
> 模型：Unknown  
> 實驗分支：`feat/v2-hardening-and-perf`  
> 開始時間（UTC）：2026-12-23T19:50:45Z ｜ 8h 硬上限：`2026-12-24T03:50:45Z`  

---

## §0. Step 0 基線盤點 (Baseline)

- **基準 Commit**：`38fb26b` (`feat/v2-hardening-and-perf`，完成 Phase 1 確定性修復 + `ast` CLI 擴充)
- **量測環境與口徑**：`/workspace/_yscb_ABTest/v2/`（`yslib.net` 真實大倉，50,211 symbols / 172 managed docs / 6 spaces），熱 daemon 在線，`scratch/bench_v2.py --suite=all --rounds=5`（1 輪預熱 + 5 輪中位數；`dirty1` 1 預熱 + 3 輪中位數）

| 基準指標 | Step 0 中位數 (ms) | Min (ms) | Max (ms) | 核心瓶頸分類 |
| :--- | :---: | :---: | :---: | :--- |
| `daemon_status` | **1,340.0** | 1,330.0 | 1,344.3 | Hotspot #3（啟動固定稅） |
| `ast_status` | **1,203.7** | 1,191.0 | 1,232.7 | Hotspot #3（啟動固定稅） |
| `kdb_status` | **1,296.0** | 1,268.5 | 1,399.0 | Hotspot #3（啟動固定稅） |
| `ast_outline` | **1,134.3** | 1,105.6 | 1,174.8 | Hotspot #3 + L0 |
| `ast_find` | **1,200.3** | 1,193.6 | 1,227.7 | Hotspot #3 + L1 |
| `ast_slice` | **1,080.4** | 1,075.1 | 1,099.0 | Hotspot #3 + L0 |
| `ast_refs` | **1,157.9** | 1,105.4 | 1,197.0 | Hotspot #3 + L1 |
| `kdb_search_clean` | **4,062.0** | 3,964.3 | 4,121.4 | Hotspot #2（前景查詢） |
| `kdb_search_md` | **3,920.3** | 3,838.9 | 4,092.4 | Hotspot #2（前景查詢） |
| `kdb_docs_check_clean` | **8,593.2** | 8,431.8 | 8,864.5 | Hotspot #2（前景文檔檢查） |
| `ast_sync_dirty1_cs` | **2,541.0** | 1,713.8 | 2,865.2 | Hotspot #1（增量同步） |
| `ast_sync_dirty1_md` | **2,974.9** | 1,618.3 | 2,983.8 | Hotspot #1（增量同步） |
| `kdb_search_dirty1_cs` | **7,640.0** | 5,225.4 | 8,512.6 | Hotspot #1 + #2（增量+查詢） |
| `kdb_docs_check_dirty1_md` | **13,694.8** | 13,678.2 | 14,333.0 | Hotspot #1 + #2（增量+檢查） |

---

## §1. 實驗總表 (Iteration Summary)

| 輪次 | UTC 時間 | 類型標籤 | 目標模組 / 檔案 | 核心假設摘要 | 實測對比（中位數 / 驗證） | 決策 | Commit SHA |
| :---: | :---: | :---: | :--- | :--- | :--- | :---: | :---: |
| P1 | 2026-12-23T20:16Z | `[BUGFIX+CLI]` | `core`, `ast`, `kdb`, `aw-coding`, `harness` | 階段 1：`virtiofs` WAL `SIGBUS`、`worker_pool` signal、`kdb` 改呼 `ast.catch_up_sync`、`kdb.on_close()`、`ast` `-k properties`/csv、`snapshot_and_reset.py` 清 WAL | `dev check` 6/6 PASS、`verify_repo_meta` PASS、0 `SIGBUS` | `KEEP` | `38fb26b` |
| R1 | 2026-12-23T20:46Z | `[PERF+BUGFIX]` | `core/surface/cli/{fast_session,entrypoint,__init__}`, `core_v2/yscb.py`, `core/filesystem/storage/database.py`, `core/surface/bootstrap/space_sync.py` | Hotspot #3：新增 `FastHotCliSession` 讓熱 Daemon RPC 免匯入 `bootstrap` 與重複編譯 `CoreSystemModule`、`_maybe_emit_update_notice` 12h 乾淨快取免載入 `packaging.installer`；順修 `database.py` 單例化通過架構測試與 `space_sync.py` `_SpaceNotifyRpcEnvelope` 過期欄位 Bug | `ast_status` 1203.7→**919.1ms (-23.6%)**、`kdb_status` 1296.0→**980.9ms (-24.3%)**、`ast_outline` 1134.3→**800.6ms (-29.4%)**、`ast_find` 1200.3→**872.0ms (-27.4%)**、`ast_slice` 1080.4→**765.7ms (-29.1%)**、`ast_refs` 1157.9→**800.6ms (-30.9%)**；`dev check` 6/6、`verify_repo_meta`、arch+launcher E2E 10/10 PASS | `KEEP` | `81bbb65` |
| R2 | 2026-12-23T21:02Z | `[PERF+BUGFIX]` | `ast/ast_engine/{store,sync_engine,engine,grammar_registry}.py`, `ast/tests/test_l1_store_and_linker.py` | Hotspot #1A：純非程式碼域增量同步定向 relink（跳過全倉 50k 符號 4-Pass 重鏈）、修補 `write_edges_diff` 對 440 空邊檔無謂 DELETE、`ast_stats_cache` 快取 O(1) `ast.status` 與 `GrammarRegistry._probe_cache` | `ast_status` 919.1→**806.6ms (-12.2%)**（`Daemon/ast.status` 146.3→**42.4ms**, `ReadSnap` 100.7→**0.21ms**）、`kdb_status` 980.9→**873.9ms (-10.9%)**、`ast_sync_dirty1_md` 2974.9→**1857.4ms (-37.6%)**、Markdown 標題異動 `WriteTx` 5504→**973ms (-82.3%)**、`edge_files` 440→**1** | `KEEP` | `26cd872` |
| R3 | 2026-12-23T21:09Z | `[PERF]` | `knowledge-db/knowledge_db/{store/schema,store/repository,sync/coordinator,embedding/service,retrieval/engine}.py`, `knowledge-db/tests/test_store_and_sync.py` | Hotspot #1B：增量同步改用 SQLite `file_spaces` 差分維護（消滅 6× `core.space.files` 1,403ms）、僅向 `ast.catch_up_sync` 傳遞髒空間、O(\|delta\|) 精確維護 `WM_TOTAL_TERMS`（消滅 1.53M postings `COUNT(DISTINCT)` 517ms）與 `WM_VECTOR_DELTA_LOG` 增量修補 `_vector_cache`（消滅 50k×512 向量全量重載 ~2.3s） | `kdb_search_dirty1_cs` 7640.0→**2289.8ms (-70.0% / 3.34×)**、`kdb_docs_check_dirty1_md` 13694.8→**8163.5ms (-40.4%)**、`ast_sync_dirty1_cs` 2541.0→**1285.2ms (-49.4%)**、`ast_sync_dirty1_md` 2974.9→**1738.1ms (-41.6%)**；`dev check` PASS、增量等價回歸 PASS | `KEEP` | `a051bd9` |
| R4 | 2026-12-23T21:18Z | `[PERF]` | `knowledge-db/knowledge_db/governance/checker.py`, `knowledge-db/module_entry.py` | Hotspot #2B：`docs_check` 剛完成 `sync_workspace(scan_spaces=True)` 後以 `trust_indexed_paths=True` 預填 `vfs_exists`/`vfs_is_dir` 快取（消滅 3,620 次 VFS 解析 / 315k `lstat` 3,559ms），並改由本地 SQLite 符號鏡像（與 AST 1:1 精確一致）解析 `anchor_files`/`verify_files`/`ancestor_files`，消滅跨進程 `ast.query_nodes` RPC（1,921ms） | `kdb_docs_check_clean` 8593.2→**1818.8ms (-78.8% / 4.72×)**（172 檔 / 0 err / 45 warn 1:1 等價）、`kdb_search_clean` 4062.0→**1349.0ms (-66.8%)**、`kdb_search_md` 3920.3→**1345.1ms (-65.7%)**；`dev check` 與 governance 測試 PASS | `KEEP` | `688049b` |
| R5 | 2026-12-23T21:26Z | `[PERF]` | `core/foundation/primitives.py`, `core/filesystem/fs/atomic.py` | Hotspot #2C：`HostPath` 建構於 POSIX 非 symlink 時免二次 `safe_realpath`、免重複區段校驗與冗餘 `Path()`/`re.split`；`SpacePath` / `is_valid_relative_segment` / `require_pure_str` 加入 ASCII/長度快篩；`resolve_contained_subpath` POSIX 免重複 `safe_realpath(deepest_existing)` | `WalkFiles` 251→**124.6ms (-50.4%)**、`kdb_docs_check_clean` 1818.8→**1413.1ms (-22.3% / 6.08× vs Step 0)**、`kdb_search_clean` 1349.0→**1216.6ms (-9.8%)**、`kdb_search_md` 1345.1→**1198.8ms (-10.9%)**、`ast_sync_dirty1_md` 1738.1→**1216.1ms (-30.0%)**、`kdb_search_dirty1_cs` 2289.8→**1888.3ms (-17.5%)**、`kdb_docs_check_dirty1_md` 8163.5→**3488.5ms (-57.3%)**；`dev check core --strict`、`verify_repo_meta` PASS | `KEEP` | `e20fe32` |
| R6 | 2026-12-23T21:37Z | `[PERF]` | `knowledge-db/{module_entry.py,knowledge_db/{sync/coordinator,store/repository,retrieval/engine,embedding/service,lexical/bm25}.py}` | Hotspot #2D：`evaluate_stage2_tolerance` O(1) 水位線快篩（消滅每查 55ms 50k 列 `count_missing_vectors` JOIN）、`sync_workspace` 複用 `pre_resolved_spaces` + `skip_summary`（消滅多餘 `core.space.list` 與 `ReadSnap`）、`HybridRetrievalEngine` 緩存預轉 `np.bool_` 向量遮罩、`load_symbols_by_ids` 略讀未用之 `members_text`/`docstring`、`search()` 單次 `load_contributes()` 與 `bm25` 內聯精確比對 | `Worker/knowledge-db.search` 493–617→**316.4ms (-35.8% ~ -48.7%)**、`ReadSnap` 74.8–139.5ms (8–9次)→**40.3ms (5次)**、`kdb_search_md` 1198.8→**1122.7ms (-6.3%)**、`kdb_docs_check_clean` 1413.1→**1398.2ms**；`dev check` & 12/12 測試 PASS | `KEEP` | `95f54f7` |
| R7 | 2026-12-23T21:44Z | `[PERF]` | `core/foundation/primitives.py`, `core/filesystem/space/{registry,rules}.py` | Phase 3 `core`：`HostPath.join` 新增 POSIX 單段規範化快路徑（經內部 `_TrustedCanonicalHostPath` 守門免重複 10 層 `safe_realpath`/`lstat` 與祖先區段校驗）、`_walk_own_entries` 改用 `cur_dir.join(d_name)`；`SpcCompiledRuleSet` 增 `_dir_only_{exact_names,rel_exact,uri_exact}` 將全部 9 條內建 `yscb://.../**` 與目錄排除規則移出 `_fallback` | 4-space `iter_raw_files` 321.9→**55.0ms (5.85×)**、6-space `WalkFiles` 124.6→**72.6ms (-41.7% / 3.46× vs R4)**、`kdb_search_clean` 1201.9→**1104.6ms (-8.1%)**、`kdb_search_md` 1122.7→**1089.5ms (-3.0%)**、`ast_sync_dirty1_cs` 1249.7→**1146.2ms (-8.3%)**、`kdb_search_dirty1_cs` 1888.3→**1777.5ms (-5.9%)**；`dev check`、`verify_repo_meta` & 10/10 測試 PASS | `KEEP` | `e2f75da` |
| R8 | 2026-12-23T21:49Z | `[PERF]` | `ast/ast_engine/{l0_service,parsers/regions}.py` | Phase 3 `ast`：`regions.py` 預編譯 inline `ts.Query`+`QueryCursor`、按 `@region.*` 宣告跳過無關層與純文字 inline 位元組前置快篩（免對無 `` ` ``/`<`/`](` 行內節點重跑 Tree-sitter）；`L0Service.query_regions` 增有界 `(lang_id, content_hash, kinds)` 512 筆 LRU 快取 | 87 檔 `extract_regions_from_tree` 208.7→**136.6ms (-34.5%, 4263==4263 精確等價)**、`core_v2 aw compile` 5298.8→**4431.4ms (-16.4%)**、`core_v2 dev check --all --strict` 32714.3→**25009.0ms (-23.6% / -7.71s)**；`dev check ast --strict` & 8/8 測試 PASS | `KEEP` | `c0a1408` |
| R9 | 2026-12-23T21:54Z | `[PERF]` | `agents-workflow/{module_entry.py,agents_workflow/{ast_adapter,compiler}.py}` | Phase 3 `agents-workflow`：`compiler.py` 以 `_COMPILER_REGION_KINDS` 精確請求 7 種編譯區段（消滅未用之 `list_item`/`task_checkbox`/`table` 序列化）；`ast_adapter.begin_region_cache_scope` 支援實例持有有界 512 筆 `(sha256, kinds)` 快取並掛載於 `AgentsWorkflowModule` 跨調用共享 | `core_v2 aw compile`（熱）4431.4→**795.4ms (`DaemonRPC` 269.8ms, 16.0×)**、`core_v2 dev check --all --strict` 25009.0→**18215.1ms (-27.2% / 累積 -14.5s)**、`validate_module_contributes` 18199.3→**5036.7ms (-72.3%)**、`ast.query_regions` 8625.9ms (40次)→**339.3ms (8次, 25.4×)**；`dev check` & 21/21 測試 PASS | `KEEP` | `c39d0d1` |
| R10 | 2026-12-23T21:57Z | `[PERF]` | `dev/dev/{ast_rules,checker}.py` | Phase 3 `dev`：`ast_rules.py` 單次 `all_nodes = tuple(ast.walk(tree))` 取代 6 次全樹走訪、`_check_symtable` 延遲計算 `_collect_comprehension_loads`（潔淨函式零呼叫）、`_check_type_ignore_comments` 預篩跳過無 `ignore`/`#` 檔之 `tokenize`、`_extract_names_from_type_expr` `isidentifier()` 快篩；`checker.py` 跨模組共享 `top_names`/`schema_cache` | 107 檔 `core` AST 掃描（`839==839` 精確等價）2532.3ms、`dev.check` Python self 8772.0→**6552.5ms (-25.3%)**、`core_v2 dev check --all --strict` 18215.1→**15636.7ms (-14.2% / 2.09× vs 32.7s)**；`dev check dev --strict` & 12/12 `test_checker` PASS | `KEEP` | `b502492` |
| R11 | 2026-12-23T22:01Z | `[PERF]` | `core/surface/bootstrap/{contract_compiler,factory}.py` | Phase 3 `core`：於 `WorkspaceKernel` 增設實例持有之有界 32 筆 `_contracts_compile_cache`，以 `manifest.json` + 模組源碼 `.py` + 兄弟 `sdk` 之 `mtime_ns`/`size` 確定性指紋快取 `compile_module_source_contracts`（消滅 `dev check` 與 `validate_module_contributes` 同次內重複子行程編譯與未改動模組重編） | 冷態重複 `core.compile_contracts` (5次) 3344.7→**48.4ms (69.1×)**；熱態 `core_v2 dev check --all --strict` 15636.7→**8213.1ms (-47.5% / 3.98× vs 32.7s)**（11 次 `compile_contracts` 7127.9→**179.7ms**）；`dev check core --strict`、`verify_repo_meta` & 9/9 `test_core_architecture` PASS | `KEEP` | `93903cd` |
| R12 | 2026-12-23T22:12Z | `[PERF]` | `ast/ast_engine/{engine,selector,sync_engine}.py`, `ast/tests/test_l1_queries_and_cli.py` | Phase 3 `ast`：`_query_nodes_from_snapshot` 改用單趟 `COUNT(*) OVER()` 視窗查詢（僅 `not rows and offset > 0` 回退計數）、`since_gen is None` 免 `JOIN files`、ASCII 查詢免 `LOWER()` 全表轉小寫；`_traverse_edges_from_snapshot` 與 `selector._fetch_candidate_rows` 移除未引用之 `JOIN files`；`sync_engine` noop 路徑複用 O(1) `ast_stats_cache` | `ast.query_nodes` `ReadSnap` 85.86→**34.20ms (-60.2% / 2.51×)**、`Daemon/ast.query_nodes` 134.72→**80.38ms (-40.3% / 1.68×)**、`ast_find` 868.6→**857.9ms**（min 842.1→823.0ms）、`ast_slice` 789.4→**774.2ms**；`dev check ast --strict` & 分頁/since_gen 回歸測試 PASS | `KEEP` | `f1664cc` |
| R13 | 2026-12-23T22:17Z | `[PERF]` | `core/foundation/codec.py` | Phase 3 `core`：`DataclassCodec` 編解碼熱路徑優化——`_check_str_valid_utf8` 增 `s.isascii()` 零配置快篩、`DcMeta` 預快取 `known_names: frozenset[str]`、`_ActiveCodecMemo` 增 `dc_getters`/`valid_encode_dcs`（消滅重複實例逐筆 `RLock`、整樹 `_has_erased_or_open_generic_for_encode` 與逐欄 `_assert_no_forbidden_encode_hint`）、`_decode_value`/`_encode_declared_value` 頂部內聯 `str`/`int`/`bool`/`float`/`None`/`_STR_VO_TYPES` 精確型別快分派與模組級 `_BARE_ENCODE_CHECKS` | 2,000 `SpaceFileEntry` `encode` 49.66→**6.40ms (7.76× / -87.1%)**、`decode` 77.86→**55.02ms (-29.3%)**；`kdb_docs_check_clean` 1398.2→**1252.3ms (-10.4% / 6.86× vs Step 0)**、`kdb_search_md` 1089.5→**1031.0ms (-5.4%)**、`kdb_search_clean` 1104.6→**1080.3ms (-2.2%)**；`dev check core --strict`、`verify_repo_meta` & 12/12 arch/codec/schema/rpc 測試 PASS | `KEEP` | `259be12` |
| R14 | 2026-12-23T22:23Z | `[PERF]` | `knowledge-db/{module_entry.py,knowledge_db/{governance/checker,store/repository}.py}` | Phase 3 `knowledge-db`：`checker.py` 以純字串取代 `_normalize_rel_path`/副檔名中之 `PurePosixPath`、新增 `_ParsedDocMeta` 單趟解析每份文檔之 `source_paths`/`related_docs`/`doc_refs`（消滅 3× 重複 `json.loads` 與 3× `_normalize_source_path_entry`）、複用 `indexed_dirs`；`module_entry.py` 於 `docs_check`/`docs_list`/`index`/`status` 合併單次 `load_contributes()`、`docs_check` 複用 `pre_resolved_spaces` + `skip_summary=True`、`status` 複用 `ast.status` 空間世代（消滅 6× `core.space.status`）；`repository.load_file_symbol_index` 增至 500 筆批次 | `run_docs_check` 365.1→**280.9ms (-23.1%, 函式呼叫 -32.1%)**、`kdb_docs_check_clean` 1252.3→**1220.1ms (-2.6% / 7.04× vs Step 0)**、`Daemon/kdb.status` 142.83→**103.19ms (-27.8%, `core.space.status` 12→6次)**、`kdb_status` 873.9→**839.0ms (-4.0%)**；`dev check` & 13/13 測試 PASS | `KEEP` | `f59a480` |
| R15 | 2026-12-23T22:28Z | `[PERF]` | `core/filesystem/{space/rules,vfs/mount}.py`, `core/metadata/contributes/workspace_builtins.py` | Phase 3 `core`：VFS `stat()` 與路徑守門熱路徑去除 `pathlib` 物件風暴——`spc_compute_rel_str` 與 `is_control_plane_reserved_path` 增 POSIX 純字串祖先/相對路徑快篩（消滅 308 次 `stat` 觸發之 58k `Path.with_segments` 與 3.6k `relative_to` 例外）；`mount._match_reverse_entry_fast` 於 `to_uri`/`iter_covering_mounts` 已驗無連結後免對各覆蓋掛載根重複 `safe_realpath` 與 `Path.parts` | `vfs.stat(308)` 235.63→**117.41ms (2.01× / -50.2%)**、`kdb_docs_check_clean` 1220.1→**1188.5ms (-2.6% / 7.23× vs Step 0)**、`kdb_search_clean` 1080.3→**1055.9ms (-2.3%)**、`dev_check_all`（熱 min）8213.1→**7350.4ms (-10.5% / 4.45× vs 32.7s)**；`dev check core --strict`、`verify_repo_meta` & 16/16 VFS/mount/space 測試 PASS | `KEEP` | `e539ab1` |
| R16 | 2026-12-23T22:33Z | `[PERF]` | `dev/dev/{ast_rules,checker,builder}.py` | Phase 3 `dev`：`ast_rules.py` 將 `_collect_comprehension_loads` 縮窄為按行號僅走訪命中候選未使用變數之單一函式（160× 降載）、`_check_type_ignore_comments` 以 `_TYPE_IGNORE_RE.search` 預篩免無關檔跑 `tokenize`、`audit_python_source` 以 `_AUDIT_NODE_TYPES` + `type(node) is` 篩除 80% 無關 AST 節點、`audit_test_base_classes` 單趟掃描＋`checker.py` 預篩 `"unittest"`；`_walk_source_files_pruned` 移前置 `is_excluded_rel_path` 免對 `__pycache__`/`.pyc` 跑 `vfs.stat`，並複用於 `builder.py` | `core_v2 dev check --all --strict` 7468.3→**6569.6ms (-12.0% / 4.98× vs 32.7s)**（`dev.check` self 5685.4→**4661.2ms, -18.0%**）；`dev build core --no-check` 1410.9→**1228.4ms (-12.9%)**（`dev.build` self 632.7→**532.3ms**）；`dev check dev --strict` & 17/17 `test_checker`/`test_builder` PASS（`843==843` 等價） | `KEEP` | `c2b0f74` |
| R17 | 2026-12-23T22:39Z | `[PERF]` | `core/filesystem/{space/registry,vfs/{provider,mount,scoped}}.py` | Phase 3 `core`：消除 `ScopedVfs.{exists,stat,read_bytes}` 二次 `_resolve_physical_dir_target`/`resolve_contained_subpath`（新增內部 `vfs_{exists,stat,read_bytes}_resolved_physical` 直接複用 `route.unmasked_host_path`）、`UriMountTable` 預計算 `_physical_root_lens` 免逐次重建字典、`space/registry.{_has_intervening_symlink,_has_ignored_space_segments}` 複用已算 `rel_str` 與純字串串接（消滅 614 次 `Path.relative_to`） | `vfs.stat(308)` 117.41→**71.17ms (-39.4% / 3.31× vs R14)**、`core_v2 dev check --all --strict` 6569.6→**6211.0ms (-5.5% / 5.27× vs 32.7s)**、`dev build core --no-check` 1228.4→**1202.5ms**、`aw compile` 964.8→**928.8ms (-3.7%)**；`dev check core --strict`、`verify_repo_meta` & 16/16 測試 PASS | `KEEP` | `30b22ac` |
| R18 | 2026-12-23T22:46Z | `[PERF]` | `core/foundation/primitives.py` | Phase 3 `core`：RPC 線路 JSON 解析與校驗熱路徑優化——拆出無配置 `_validate_wire_json_node` 以精確內建 `type(cur) is` 快分派（消滅熱路徑 ABC `isinstance(..., Mapping/Enum)` 與 `clone=False` 空字典配置）、上提 `_parse_strict_json_float`/`_reject_nonfinite_json_constant` 並對無 `\u` 轉義之 `strict_parse_json_object` 改跑純深度檢核 `_validate_parsed_json_depth_only` | 5× `strict_parse_json_object` 65.95→**21.45ms (3.07× / -67.5%)**、5× `validate_wire_json_object` 48.93→**7.26ms (6.74× / -85.2%)**；`core_v2 dev check --all --strict` 6211.0→**5952.5ms (-4.2% / 5.50× vs 32.7s)**、`kdb_docs_check_clean` 1188.5→**1162.2ms (7.39× vs Step 0)**；`dev check`、`verify_repo_meta` & 12/12 測試 PASS（並完成 `aw` 35/35 + `aw-coding` 9/9 全量掃蕩驗證） | `KEEP` | `b46ebf7` |
| R19 | 2026-12-23T23:00Z | `[PERF]` | `knowledge-db/knowledge_db/{store/repository,retrieval/engine}.py`, `knowledge-db/tests/test_store_and_sync.py` | Phase 3 `knowledge-db`：增量寫入零擾動原位保留——`apply_stage1_delta` 對 64 檔以內增量改先比對既有 `symbols`+`postings` 與 `symbol_vectors` 輕量中繼資料，完全未變符號跳過 `DELETE`/`INSERT`（僅行號位移走單次 `UPDATE`）、未變向量原位保留免重寫 2KB BLOB 與 WAL 檢查點風暴、`file_spaces`/`managed_docs`/`unmanaged_docs` 僅異動才寫、無異動時跳過 `avgdl` 與 `symbol_vectors` 重掃、`WM_VECTOR_DELTA_LOG` 僅記真正變動檔且增至 64 筆；`engine.py` 於空 delta 時連帶保留 `_mask_cache` | `Camera2D.cs`（107 符號 / 1,995 postings）`WriteTx` 1506.29→**15.43ms (97.6× / -99.0%)**、`ReadSnap` 309.97→**55.90ms (5.55×)**、全命令 3866.1→**2217.2ms (-42.7%)**；`kdb_search_dirty1_cs` 1777.5→**1590.4ms (-10.5% / 4.80× vs Step 0)**、`kdb_docs_check_dirty1_md` 3488.5→**2960.9ms (-15.1% / 4.63× vs Step 0)**；`dev check` & 4/4 `test_store_and_sync`（含新增零擾動與局部編輯回歸測試）PASS | `KEEP` | `7f5d763` |
| R20 | 2026-12-23T23:10Z | `[PERF]` | `core/execution/runtime/services.py`, `core/metadata/config/matrix.py`, `core/metadata/contributes/surface_helpers.py` | Phase 3 `core`：消滅 Worker 每次步驟 63ms 服務重建風暴與 `ConfigStore.fingerprint()` 7.8ms 磁碟全重讀——(1) 移除 `_stat_surface_sig` 與 `services.py` 中冗餘之 `state.db`/`-wal`/`-shm` 雜湊（`SpaceRegistry.build_stateless_readonly_matcher` 本身即藉 `_make_refreshable_ro_bundle_getter` 動態刷新），杜絕 `core.space.scan`/`ack_cursor` 觸發 Worker 全清快取重編 `ContributesAggregator`+`VfsHub`+`LocaleCatalog`；(2) `_stat_surface_sig` 與 `surface_helpers` 藉 `DirEntry.is_symlink`/`is_dir` 免 POSIX 二次 `lstat` 並前置略非 `.json`；(3) `ConfigStore.fingerprint()` 增具 20ms 競態守門與寫鎖/重載即時失效之 stat 簽章快取，且 `services.py` 命中表面簽章即複用 `cfg_fp` | `ConfigStore.fingerprint()` 7.80→**0.126ms/call (61.9×)**、`worker _for_module` 63.15(scan後)/9.90(熱)→**1.016ms/call (62.2× / 9.74×)**；`kdb_search_dirty1_cs` 1590.4→**1332.9ms (-16.2% / 5.73× vs Step 0)**、`kdb_docs_check_dirty1_md` 2960.9→**2349.4ms (-20.7% / 5.83× vs Step 0)**、`ast_sync_dirty1_md` 1380.2→**1134.4ms (-17.8%)**、`ast_find` 857.9→**815.0ms (-5.0%)**、`kdb_status` 839.0→**802.7ms (-4.3%)**、`ast_status` 806.6→**780.7ms (-3.2%)**、`kdb_search_clean` 1055.9→**1032.1ms**；`dev check`、`verify_repo_meta` & 全部非 symlink 測試 PASS | `KEEP` | `9206c36` |
| R21 | 2026-12-23T23:14Z | `[PERF]` | `knowledge-db/knowledge_db/store/repository.py`, `knowledge-db/tests/test_store_and_sync.py` | Phase 3 `knowledge-db`：同 `symbol_id` 修改原位 `UPDATE`＋`postings` 詞項級差分——`_plan_incremental_symbol_diff` 擴充回傳 `_IncrementalSymbolDiffPlan`，對內容微調但 `symbol_id` 留存之符號（如 Markdown 章節增改一句或大類別微調）保留既有 `sym_rowid` 原位 `UPDATE symbols`，並對 `postings` 做精確 `(term, f_*)` 三態差分（僅刪除消失詞、更新詞頻變動詞、插入新增詞；完全未變之數百上千詞項零 B-tree 寫入），同步將 `removed_diff_terms`/`added_diff_terms` 納入精確 `WM_TOTAL_TERMS` 計算 | `kdb_docs_check_dirty1_md` `WriteTx` 1333.90→**5.28ms (252.6× / -99.6%)**、單次剖析 3218.1→**1874.6ms (-41.7%)**、中位數 2349.4→**1860.3ms (-20.8% / min 1649.8ms / 7.36× vs Step 0)**、`ast_sync_dirty1_cs` 首次破秒 **997.1ms**；`dev check` & 4/4 `test_store_and_sync`（含原位差分與刪增回歸斷言）PASS | `KEEP` | `f38b1db` |
| R22 | 2026-12-23T23:22Z | `[PERF]` | `dev/dev/{ast_rules,discovery,checker}.py` | Phase 3 `dev`：跨模組共享 `type_expr_cache`、`ast.Slice` 快速跳過與 `is_excluded_rel_path` 去 `PurePosixPath`（原擬以 `getattr`/`__dict__` 取代 `ast.walk`，受 `FORBIDDEN_DYNAMIC_REFLECTION` 規則所限故僅保留前段） | `dev check --all --strict` 6115.8→**6200.7ms（無實質收益，落於雜訊帶）**；17/17 測試全過但未達 `KEEP` 門檻 | `REVERT` | *(reverted)* |
| R23 | 2026-12-23T23:28Z | `[PERF]` | `core/filesystem/vfs/{mount,provider,scoped}.py` | Phase 3 `core`：消滅 VFS 讀寫熱路徑 23 次重複祖先 `lstat`——(1) 新增內部 `vfs_iter_covering_mounts_verified` 供 `scoped.py` 對剛經 `PhysicalDirectoryProvider` `resolve_contained_subpath` 核驗之路徑免重跑全鏈 `has_symlink_raw_path`（寫檢並複用 `vfs_physical_mount_root_lens`）；(2) `vfs_read_bytes_resolved_physical` 於 POSIX 改走單次 `os.lstat` + `os.open(O_RDONLY\|O_NOFOLLOW)` + `os.fstat` `ino/dev` 校驗（免重跑 11 層祖先 `has_symlink_raw_path`）；(3) `vfs_exists_resolved_physical` 合併為單次 `os.lstat` | 5× `aw.compile_cmd` 熱態 264.3→**164.5ms (-37.8% / 1.61×, min 156.0ms)**、`aw compile` CLI 934.6→**900.0ms (min 897.8ms, 5.89× vs pre-R8)**、`dev check --all --strict` 6115.8→**5899.6ms (min 5808.9ms, 5.55× vs 32.7s)**、`kdb_docs_check_clean` 1164.3→**1138.9ms (7.55× vs Step 0)**；`dev check`、`verify_repo_meta` & 15/15 測試 PASS | `KEEP` | `c367542` |
| R24 | 2026-12-23T23:36Z | `[PERF]` | `ast/ast_engine/{store,sync_engine}.py` | Phase 3 `ast`：增量同步零擾動符號／邊差分與 O(1) 統計快取更新——(1) `upsert_file_and_symbols` 改比對既有 `symbols`（22 欄完全一致即零寫入、同 `symbol_id` 修改原位 `UPDATE` 避免觸發 8 索引重寫與 `folded_groups` 級聯刪除、僅增刪真正異動符號與缺少之 `file_spaces`）；(2) `write_edges_diff` 對 `force_files` 先比對既有邊元組，完全一致即跳過 `DELETE`/`INSERT`（免 3 索引重寫）；(3) 新增 `save_status_stats_cache_incremental` 於 `body_only` 增量以 O(1) 差分更新 `ast_stats_cache`（免 50k 符號 `JOIN` 與 241k 邊掃描） | `Camera2D.cs` `ast.sync` 內部耗時 689.3→**465.4ms (-32.5%, `edge_files` 1→0)**、`ast_sync_dirty1_cs` 997.1→**952.0ms (min 926.8ms / 2.67× vs Step 0)**、`kdb_docs_check_dirty1_md` 1860.3→**1477.5ms (-20.6% / min 1312.4ms / 9.27× vs Step 0)**；`dev check ast --strict` & 13/13 `test_l1_store_and_linker` PASS | `KEEP` | `7e233c3` |
| R25 | 2026-12-23T23:40Z | `[BUGFIX @ _meta/sub_module_design/core_v2_module_specs/execution/runtime.md]` | `core/execution/runtime/worker_pool.py` | Phase 3 `core` 地毯式測試掃蕩揪出 `1463c07c` (`sub_07-sub_10`) 導入之確定性 Bug：`OneShotVenvHost._acquire_turn_handle` 誤用零磁碟 I/O 之 `boot_meta_key` 短路（無 epoch 保護），導致冷回合中修改 Tier 1 源碼時未優雅淘汰舊 Worker 與執行 `on_init` closer 而回傳過期結果；恢復以磁碟源碼雜湊 `boot_fingerprint == target_fp` 判重（保留 `HotWorkerPool` epoch 守門快路徑） | `dev check core --strict`、`verify_repo_meta`、`test_surface_cli_e2e_bootstrap` + `test_surface_cli_e2e_launcher` **2/2 PASS**（修復 `test_cli_bootstrap_and_obs_group` 中途熱更失敗） | `KEEP` | `0fb0a79` |
| R26 | 2026-12-23T23:51Z | `[PERF]` | `agents-workflow/agents_workflow/compiler.py` | Phase 3 `agents-workflow`：編譯器 VFS 讀穿合併與 ASCII 位元組偏移快路徑——(1) `_run_stage_batch` 對 ASCII 原文免逐巨集 `text[:start_char].encode("utf-8")` 切片並於無語法區段時跳過 `_classify_enclosing_region`；(2) `SKILL.md`/locales/refs/scripts/assets/standards/templates/entries 改採單次直讀（捕獲 `FileNotFoundError`）消滅 100+ 次冗餘 `vfs.exists`，每支 Skill 以單次 `iter_entries` 預判 `references`/`scripts`/`assets` 存在性並快取 `standard://` 原文免重讀 | `dev check --all --strict` 5899.6→**5760.5–5782.0ms (min 5511.3ms / 5.68× vs 32.7s)**；`dev check` & 35/35 `agents-workflow` 測試 PASS | `KEEP` | `6cfbf8c` |
| R27 | 2026-12-23T23:57Z | `[PERF]` | `core/filesystem/vfs/{mount,provider,scoped}.py` | Phase 3 `core`：VFS `iter_entries` 均勻可讀子樹 O(1) 免逐項過濾與 POSIX 目錄走訪去重複 `relpath`/`lstat`——(1) `mount.py` 新增 `vfs_has_strict_submount_under`；(2) `scoped.py` 新增 `_is_uniform_readable_physical_subtree` 嚴格驗證無子掛載且涵蓋掛載於全子樹維持可讀，使 `module.source://`/`module://`/`storage://`/`cache://` 等目錄列舉免逐項重跑 `vfs_inspect_mount_route`（原本佔 79.2% 耗時）；(3) `provider.py` `PhysicalDirectoryProvider.iter_entries` 於 POSIX 免 `ent.is_symlink()` 後二次 `is_symlink_or_reparse`、非遞迴免 `safe_realpath(root)`、遞迴按目錄預計算前綴免逐檔 `os.path.relpath`/`Path()` | `iter_entries(module.source://core, rec=True)` (308 項) 38.08→**3.57ms (10.67× / -90.6%)**、5× `aw compile` `DaemonRPC` 164.5→**120.3ms (-26.9% / 1.37×, min 116.4ms)**、`aw compile` CLI 900.0→**881.4ms (min 861.1ms / 6.01× vs pre-R8)**、`dev check --all --strict` 5782.0→**5524.5ms (min 5490.4ms / 5.92× vs 32.7s)**、`dev build core --no-check` 1202.5→**1168.8ms**；`dev check`、`verify_repo_meta` & 25/25 非 symlink 架構與 VFS 測試 PASS | `KEEP` | `c7e958b` |
| R28 | 2026-12-24T00:08Z | `[PERF]` | `ast/ast_engine/{store,linker}.py` | Phase 3 `ast`：`body_only` 增量同步精準化型別 BFS 與純非程式碼快路徑——(1) `load_body_only_context` 對純非程式碼（無 `is_code_domain`/`imports`）髒檔略過 `import_bindings`、`folded_groups` 與 16 跳型別／欄位 BFS（原因 Markdown 提及類別名而拖入數千個 C# 類別與成員），排除含 `://` 之外部 URL 掃描，並僅對帶非行號 `#anchor` 之引用檔載入符號；(2) 程式碼髒檔 BFS 改以髒檔宣告型別、直接匯入型別與 1 跳欄位／基底型別為種子，移除無用之多跳欄位型別遞迴爆炸；(3) `run_body_only_link` 於純非程式碼髒檔略過 `_pass3_type_dag_and_fields` | `docs/README.md` `AST Sync [body_only]` 561.8→**261.3ms (-53.5% / 2.15×)**（`WriteTx` 345.85→**52.70ms, 6.56×**、`DaemonRPC` 686.6→**381.3ms (-44.5%)**）、`ast_sync_dirty1_md` 1134.4→**1040.7ms (min 977.9ms / 2.86× vs Step 0)**；`dev check ast --strict` & 17/17 測試（且完成 `ast` 41/41 + `kdb` 30/30 全量掃蕩）PASS | `KEEP` | `fb3ddd9` |
| R29 | 2026-12-24T00:15Z | `[PERF]` | `core/{filesystem/{storage/database,space/registry,vfs/scoped},surface/bootstrap/contract_compiler}.py` | Phase 3 `core`：冷啟動微內核 `CreateKernel`（245→141ms）與 `ModuleDatabase` 開庫熱路徑大瘦身——(1) `database.py` `_stg_bootstrap_and_migrate` 前置免寫鎖版本快查、`_stg_checkpoint_residual_wal_on_open` 移除對剛開啟 WAL 必為真的 `-shm` 存在誤判（僅在非空 `-wal` 時觸發截斷與重開）；(2) `space/registry.py` `_resolve_uri_safe` 複用 `_audit_and_bind_space_uri` 已解之 `HostPath`、`_compile_all_spaces` 新增單次編譯內 `uri_resolve_cache` 與 `dep_payload_cache` 消滅 521 次重複 URI 實體解析與 O(N²) 雜湊；(3) `vfs/scoped.py` `try_get_physical_path` 複用 `route.unmasked_host_path`；(4) `contract_compiler.py` `persist_core_disk_index_if_present` 合併雙重讀取並於非磁碟核時提前返回 | `SpaceDb/Migrate` 70.42→**0.07ms (1,006×)**、`SpaceDb` 90.17→**3.45ms (26.1×)**、`SpaceAndServices` self 58.75→**32.86ms (-44.1%)**、`CreateKernel` 245.39→**141.64ms (-42.3% / 1.73×, 5× 內嵌中位 123.6ms)**、`daemon_status` 1340.0(Step 0)/1246→**1208.8ms (min 1194.6ms)**；`dev check`、`verify_repo_meta` & 26/26 測試 PASS | `KEEP` | `9756c57` |
| R30 | 2026-12-24T00:23Z | `[PERF]` | `knowledge-db/knowledge_db/{retrieval/engine,store/repository,lexical/bm25}.py` | Phase 3 `knowledge-db`：混合檢索候選水合前置過濾與 BM25 計分熱路徑優化——(1) `engine.py` 在建置 `winner_ids` 前依 `VECTOR_ONLY_COSINE_MIN` (0.70) 濾除必遭 `fuse_rrf_rankings` 丟棄之低餘弦純向量候選（1,017→25 筆），並傳入記憶體已有之 `vec_cache.file_spaces_map` 免二次查 `file_spaces`；(2) `repository.py` `load_symbols_by_ids` 批次上限 200→900 並支援 `preloaded_file_spaces`；(3) `bm25.py` 預乘 `q_idf` 與欄位權重、按需延遲計算欄位分母、免多餘 `frozenset` 配置並對 ASCII 字母數字識別符免正則 `_PUNCT_STRIP_RE.sub` | `KeyCombo` `winner_ids` 1,017→**25** / `load_symbols_by_ids` 11.67→**0.56ms (20.8×)**、`事件匯流排 md` `winner_ids` 1,006→**120** / `load_symbols_by_ids` 11.49→**1.52ms (7.56×)**、`score_bm25_candidates` 14.0→**12.4ms (-11.4%)**、`kdb.search` `ReadSnap` 20.78→**16.54ms (-20.4%)**；`dev check` & 16/16 測試 PASS（已捨棄無收益之子矩陣複製） | `KEEP` | `2f9304c` |
| R31 | 2026-12-24T00:29Z | `[PERF]` | `dev/dev/ast_rules.py` | Phase 3 `dev`：靜態規則引擎 AST 走訪與符號表去重加速——(1) 新增靜態強型別迭代走訪 `_collect_audit_nodes_fast` 取代泛用 `ast.walk(tree)`（消滅 203 萬次 `getattr` 與 336 萬次 `iter_fields`，冷門節點保底 `ast.iter_child_nodes`）；(2) `audit_test_base_classes` 改走語句區塊堆疊跳過 95% 表達式節點；(3) `_check_symtable` 每作用域單次呼叫 `table.get_symbols()`（減半 15.5 萬次 `symtable.lookup`）；(4) `_collect_used_names` 僅在頂層匯入尚有未命中時才解析型別註解與型別下標字串（消滅 ~90% 冗餘 `ast.parse(mode="eval")`） | 250 檔 AST 審計 2563.5→**2051.5ms (1.25× / -512ms, 888==888 零誤差)**、`dev check --all --strict` 5524.5→**5059.3ms (-8.4% / min 5041.0ms / 6.47× vs 32.7s)**；`dev check dev --strict` & 12/12 `test_checker` PASS | `KEEP` | `6706f8b` |
| R32 | 2026-12-24T00:34Z | `[PERF]` | `ast/ast_engine/{l0_service,parsers/custom_parsers}.py` | Phase 3 `ast`：內建解析器與 Markdown 後處理進程內自派發免跨進程 RPC 往返——(1) `l0_service.py` 對 `ast` 自有純函式 `ast.parse_html`/`ast.parse_css`/`ast.parse_spice`/`ast.refine_markdown` 改走進程內直呼（非內建第三方 `parser_task`/`post_parse_tasks` 仍走 `ctx.call`），完全消除 `Worker→Daemon→同 Worker` 之整樹序列化往返（原先單檔即耗 22.84ms）；(2) `refine_markdown_items` 加入 `"]("` 與 `` "`" `` 行級快篩免對純文字行重複建 `Span`、`bisect` 與正則掃描 | `ast.refine_markdown` RPC（22.84ms）完全歸零、`docs/README.md` `Daemon/ast.outline` **14.94ms**（`ast_outline_md` 776.0ms / min 754.8ms）、`kdb_search_dirty1_cs` 1332.9→**1281.5ms (min 1067.7ms / 5.96× vs Step 0)**、`kdb_docs_check_dirty1_md` 1477.5→**1456.5ms (min 1444.4ms / 9.40× vs Step 0)**、`ast_sync_dirty1_md` min **964.7ms**；`dev check` & 7/7 測試 PASS | `KEEP` | `cd31ae8` |
| R33 | 2026-12-24T00:37Z | `[PERF]` | `dev/{module_entry.py,dev/checker.py}` | Phase 3 `dev`：內容定址 Python AST 審計快取與外掛檢查器預載——(1) 於 `DevModule` 實例增設 512 筆有界 `_py_audit_cache`（鍵為 `(rel_posix, blake2b-128, is_core_source, is_test_file)`），於套用 `policy`/`ignore` 前快取原始 `tuple[CheckFinding, ...]`（無全域可變狀態、無 mtime 競態、100% 純函式語意）；(2) `check_modules(all=True)` 預載單次 `ctx.load_contributes()` 複用 `check_validators` 列表；(3) 預拆分 `tuple(rel_posix.split("/"))` 並以單次 `vfs.stat` 取代重複呼叫 | `dev check --all --strict` 5059.3→**1915.2ms (-62.1% / 2.64×, min 1814.0ms / 17.1× vs pre-R8 32.7s)**（`dev.check Self` 3471.12→**313.15ms, 11.1×**）；`dev check dev --strict` & 12/12 `test_checker` PASS | `KEEP` | `800f9e6` |
| R34 | 2026-12-24T00:46Z | `[PERF]` | `core/filesystem/space/{registry,scanner,rules}.py` | Phase 3 `core`：6 空間增量掃描與規則比對熱路徑大提速——(1) `registry.py` 新增輕量 `SpcScanFileEntry` 與 `spc_iter_scan_files` 專供 `SpaceScanner`，`_walk_own_entries` 改於目錄層預計算 `cur_d_coords`、`cur_cp_fast_safe`（子樹遠離 yscb/host/proj 根時以 `d_name=='.git'` O(1) 快篩）與 `cur_rel_dir_prefix`（免每檔重驗 5 層祖先段，單檔僅 1 次 `is_valid_relative_segment`），將 `d_ent.stat()` 延至規則命中後執行，POSIX 路徑免對未異動檔重複建 `HostPath`/`Path`/`SpacePath` 與 30k 次 `islink`；(2) `scanner.py` `_read_stored_files` 內聯純 ASCII 型別快驗、`_scan_locked` 提升不變條件與全重用 O(1) 短路並僅於異動檔延遲建 `HostPath`；(3) `rules.py` `matches_fast` 消滅生成器配置並反向先測檔名副檔名 | 6-space `SpaceScanner.scan()` 62.68→**23.03ms (2.72× / -63.3%, 函式呼叫 -78.5%)**；`kdb_search_clean` 1032.1→**1000.0ms (min 976.8ms / 4.06× vs Step 0)**、`kdb_search_md` 1031.0→**988.9ms (min 976.5ms / 首次破秒 / 3.96×)**、`kdb_docs_check_clean` 1138.9→**1101.9ms (min 1101.7ms / 7.80×)**；`dev check`、`verify_repo_meta` & 25/25 非 symlink 架構與 VFS/Space 測試 PASS | `KEEP` | `61a6dcc` |
| R35 | 2026-12-24T00:57Z | `[PERF]` | `agents-workflow/{module_entry.py,agents_workflow/{_vfs_cache,macro_parser,builtins_macros,compiler}.py}` | Phase 3 `agents-workflow`：編譯器巨集解析快路徑、O(1) 任務索引表與唯讀 `module://` 實例快取——(1) 新增實例持有有界 `ModuleVfsCache`（僅快取不可變 `module://` 且依實體根隔離、於重載／組態異動／卸載清空），絕不快取 `module.source://` 與 `project://`；(2) `macro_parser.py` `_parse_string_literal` 增 `str.find` C 速無跳脫快路徑，`parse_macro_invocations` 改增量維護行號與位元組偏移（消滅 O(N×M) 切片編碼）；(3) `builtins_macros.py` 為 `eval_macro_task` 建立 O(1) `tasks_by_id_cache`、`skill_subpath_cache` 並以純字串分割取代 `_compute_rel_posix` 中之 `PurePosixPath`；(4) `compiler.py` 以直讀捕獲 `IsADirectoryError` 消滅 `_collect_dir_children` 之逐檔 `vfs.stat()` | `dev check --all --strict` 1915.2→**1650.0ms (-13.8%, min 1558.6ms / 19.83× vs pre-R8 32.7s)**（`Daemon/dev.check` 1156.4→**877.1ms**、`validate_module_contributes` Self 609.4→**359.9ms (-40.9%)**）；`aw compile` 881.4→**830.3ms (-5.8%, min 820.2ms / 6.38× vs pre-R8)**；`dev check` & 35/35 測試 PASS | `KEEP` | `c03105d` |
| R36 | 2026-12-24T01:03Z | `[PERF]` | `core/foundation/{observability,profiler}.py` | Phase 3 `core`：全域飛行日誌寫入與 RSS 探測熱路徑大降耗——(1) `observability.py` 新增 `_is_symlink_stat` 複用既有 `os.lstat`（消滅 `_ensure_log_parent_dir`/`_verify_log_target` 二次 `lstat` 與已存在目錄之 `os.makedirs`）；`LogRotator._append_internal` 改以單次 `target_st.st_size` 判輪替（僅 1-byte 邊界才讀尾位元組，消滅每次附加之重複 `open`/`fstat`/`seek`/`read`/`close`），並以 `os.lseek(fd, 0, SEEK_END)` 取代 `os.fstat(fd)`（於 `in_place_keep is None` 完全免第二次大小查詢，徹底消滅 `virtiofs` 上 2.4ms/次之 `FUSE_GETATTR` 阻塞）；(2) `profiler.py` `FlightLogRouter` 按日快取 `daily`/`perf` 已解輪替器免每次重跑 `_resolve_contained_log_subpath`（仍由 `LogRotator` 每次驗證祖先非連結），`_read_linux_rss_kb` 改讀原始位元組免全檔解碼切行 | 全線 10 項 CLI 基準全面刷新紀錄：`daemon_status` 1208.8→**1155.4ms (-53.4ms)**、`ast_status` 780.7→**749.6ms (-31.1ms)**、`kdb_status` 802.7→**791.6ms**、`ast_outline` 800.6→**752.9ms (-47.7ms)**、`ast_find` 815.0→**794.7ms**、`ast_slice` 765.7→**755.1ms (min 722.8ms)**、`ast_refs` 800.6→**754.5ms (-46.1ms)**、`kdb_search_clean` 1000.0→**937.2ms (-62.8ms / 4.33× vs Step 0)**、`kdb_search_md` 988.9→**964.6ms (4.06×)**、`kdb_docs_check_clean` 1101.9→**1068.8ms (8.04×)**；`dev check`、`verify_repo_meta`、21/21 非 symlink + tmpfs 含 symlink 完整 `observability` 測試 PASS | `KEEP` | `fdba539` |
| R37 | 2026-12-24T01:08Z | `[PERF]` | `knowledge-db/knowledge_db/{governance/checker,store/repository}.py` | Phase 3 `knowledge-db`：`docs_check` 消滅無效 `ast.query_nodes` RPC 與三趟 `doc_refs` 重掃——(1) `_prewarm_demand_driven_sql` 於 `trust_indexed_paths=True`（剛完成 `sync_workspace`）將不在 `indexed_files`/`indexed_dirs` 內之非索引檔案直接標記空符號集，徹底消滅對未索引根設定檔之 `ast.query_nodes` RPC（57.45ms + 6× `core.space.status`）；(2) `_parse_doc_meta` 單趟預拆分 `backtick_refs` 與 `link_refs` 消滅三輪 `dict.get`/`strip` 重複掃描；(3) `_is_host_absolute` 僅於含 `:` 或 `/` 開頭時檢測避免 7,263 次 `.strip().lower()`；(4) `find_type_files_by_names` 與 `load_file_symbol_index` SQLite `IN` 批次升至 900 | `kdb_docs_check_clean` 1068.8→**1020.7ms (-48.1ms, min 1007.9ms / 8.42× vs Step 0)**（`WorkerStep` 539.3→**437.9ms (-18.8%)**、`ast.query_nodes` **1→0 次**、`core.space.status` **23→17 次**、`ReadSnap` 35.9→**29.0ms**）；`kdb_search_md` **955.2ms (min 943.7ms)**；`dev check` & 10/10 `test_governance` PASS | `KEEP` | `af228df` |
| R38 | 2026-12-24T01:17Z | `[PERF]` | `core/surface/cli/{index,entrypoint,fast_session}.py` | Phase 3 `core`：CLI 熱路徑單模組任務索引快速解碼與 `core` 組態單次讀取複用——(1) `index.py` 新增內部 `cli_load_index_for_argv`（命中 `.cache/tasks.index.json` 全指紋後僅解碼 `argv` 首目標模組之 1 份 `ModuleTasksIndex`，免為單一子命令反序列化其餘 4~5 模組共 ~150 筆任務；遇 `--help`/錯參自動退回全量 `load_all()` 保 100% 等價），並為 `_validate_cli_token_seq` 加 ASCII 可印快篩；(2) `entrypoint.py` `_load_cli_security_policy` 讀一次 `core_doc` 後直接查表並透傳至 `_load_cli_flight_log_config` 與 `FastHotCliSession`（消滅 5 次重複 `ConfigStore.get_module_dict(core)` 磁碟讀取），`_maybe_emit_module_drift_notice` 複用 `shared_cfg_store`，熱呼叫免重讀 `boot_id` 與未啟用飛行日誌時免讀 RSS | `kdb_docs_check_clean` 1020.7→**992.4ms (首次破秒!! min 988.8ms / 8.66× vs Step 0)**、`ast_slice` 755.1→**732.1ms (-23.0ms)**、`kdb_status` 791.6→**775.4ms (-16.2ms)**、`kdb_search_md` 955.2→**952.3ms (min 937.3ms / 4.12×)**；`dev check`、`verify_repo_meta` & 10/10 架構＋啟動器 E2E 測試 PASS | `KEEP` | `f98394e` |
| R39 | 2026-12-24T01:26Z | `[PERF]` | `core/filesystem/vfs/{mount,scoped}.py` | Phase 3 `core`：零配置覆蓋掛載配對 `vfs_iter_covering_mount_pairs_verified`、直查 `table._providers.get` 與 `".git"` 剪枝 | `profile_dev_check` 767.0→**607.94ms (-20.7%)**、`_check_scheme_read_error` 160→**24ms (6.7×)**、`dev check --all --strict` 1650.0→**1564.7ms**、`aw compile` 830.3→**804.2ms** | `KEEP` | `c435d3f` |
| R40 | 2026-12-24T01:29Z | `[PERF]` | `dev/dev/{discovery,checker}.py` | Phase 3 `dev`：預編譯忽略樣式 `CompiledExcludePatterns`、無 `**` 純字串 Glob 快路徑、命中 `py_audit_cache` 免解碼與跨模組複用 `validated_policy` | `profile_dev_check` 607.94→**517.64ms (-14.9%)**、`match_posix_glob` 24→**8ms (3.0×)**、`dev check --all --strict` 1564.7→**1514.8ms**、`dev build core --no-check` 1168.8→**1156.5ms** | `KEEP` | `d05fcdc` |
| R41 | 2026-12-24T01:34Z | `[PERF]` | `core/filesystem/space/registry.py`, `core/surface/bootstrap/space_sync.py` | Phase 3 `core`：`SpaceRegistry` 預計算 `pos_entry_prefixes` 前綴剪枝＋單次 `lstat` `_probe_target_lstat_kind`，`rebind_readonly_matcher_impl` 快取 `ro_specs` 並先匹配規則後驗保留路徑 | `profile_dev_check` 517.64→**477.60ms (-7.7%)**、`is_protected` 134→**95ms (-29.1%)**、`kdb_docs_check_clean` 992.5→**986.0ms (min 976.1ms)** | `KEEP` | `cf25bc3` |
| R42 | 2026-12-24T01:36Z | `[PERF]` | `core/foundation/primitives.py`, `core/filesystem/fs/atomic.py` | Phase 3 `core`：`HostPath.join` 擴充多段 POSIX `_TrustedCanonicalHostPath` 快路徑、`resolve_contained_subpath` 以 `root.join(*cleaned)` 消滅二次 12 層 `realpath` | `profile_dev_check` 477.60→**404.39ms (-15.3%)**、`resolve_contained_subpath` 187→**105ms (-43.9%)**、`_joinrealpath` **-52.8%**、`dev check --all --strict` 1514.8→**1465.3ms** | `KEEP` | `30a084d` |
| R43 | 2026-12-24T01:43Z | `[PERF]` | `ast/ast_engine/engine.py`, `knowledge-db/{knowledge_db/sync/coordinator,module_entry}.py` | Phase 3 `ast`+`kdb`：`since_gen` 兩段式 `files→idx_sym_file` 查詢免 50k `JOIN`、`current_ast_gen<=acked_ast_gen` 跳過空 RPC、僅對變動空間 `ack_cursor`、落實髒態 `skip_summary` 與複用 `space_merkles` | `kdb_docs_check_dirty1_md` 1447.7→**1199.6ms (-17.1%, 11.42×)**、`kdb_search_dirty1_cs` 1171.4→**1111.4ms (min 995.5ms)**、`ast_sync_dirty1_cs` **881.7ms**、`ast_sync_dirty1_md` **895.8ms**、`kdb_docs_check_clean` **976.3ms (8.80×)** | `KEEP` | `b8ce739` |
| R44 | 2026-12-24T01:47Z | `[PERF]` | `core/foundation/codec.py` | Phase 3 `core`：`DataclassCodec` 進程級 `valid_encode_dcs` 弱引用快取、`_strict_json` 精確型別快分派與 `Optional[T]` 零例外短路 | `profile_aw_validate` 1019.85→**926.13ms (-9.2%)**、`_encode_by_type` 123→**63ms (1.95×)**、`_strict_json` 51→**26ms (1.96×)**、`dev check --all --strict` **1402.7ms**、`aw compile` **791.1ms (首破 800ms)** | `KEEP` | `0a5d435` |
| R45 | 2026-12-24T01:52Z | `[PERF]` | `agents-workflow/agents_workflow/{compiler,macro_parser}.py` | Phase 3 `aw`：純字串 `_apply_char_edits` 免雙向 UTF-8 轉換、增量 `(last_c,last_b)` 位元組偏移、零配置 `_classify_enclosing_region` 與 `()`/單字串巨集快解析 | `profile_aw_validate` 926.13→**864.40ms (-6.7%)**、`_run_stage_batch` 469→**315ms (-32.8%)**、`str.encode` **-78%**、`dev check --all --strict` **1384.3ms** | `KEEP` | `8bcdc8a` |
| R46 | 2026-12-24T01:56Z | `[PERF]` | `core/filesystem/fs/atomic.py` | Phase 3 `core`：`_walk_nonsymlink_path` POSIX 單趟 `realpath` 驗證快路徑（22→10 次 `lstat`） | `profile_aw_validate` 864.40→**834.59ms**、`dev check --all --strict` **1373.2ms (min 1313.9ms / 24.9×)**、`aw compile` **781.7ms (6.78×)**、`daemon_status` **1126.2ms**、`ast_status` **729.2ms**、`kdb_status` **757.5ms** | `KEEP` | `34de1bb` |
| R47 | 2026-12-24T02:03Z | `[PERF]` | `core/foundation/primitives.py`, `core/surface/{cli/index,bootstrap/{provider_adapter,contract_compiler,factory}}.py` | Phase 3 `core`：`require_typed_{tuple,frozenset}` 精確型別零 ABC 快路徑與 `CreateKernel` 跨階段複用已驗 `tasks.index.json`（`_BootModuleProviderAdapter` 維持活規格 1:1 簽名） | `CreateKernel` 129.68→**112.19ms (-13.5%)**、`Kernel/Dispatcher` 49.42→**35.23ms (-28.7%)**、`Kernel/TasksIndex` 10.57→**7.40ms (-30.0%)** | `KEEP` | `3a63161` |
| R48 | 2026-12-24T02:21Z | `[PERF]` | `core/metadata/contributes/{aggregator,validator}.py` | Phase 3 `core`：`_compute_target_stat_sig` POSIX 免重複 `is_symlink_or_reparse`/延後 `.json` 排序，與 `ctb_deref_schema_info` 無 `$ref` 快路徑 | 同機 A/B：`warm_core_20` 60.04→**29.43ms (2.04×)**、`cold_core_5` 79.83→**61.91ms (-22.4%)**、`cold_aw_5` 362.81→**315.07ms (-13.2%)** | `KEEP` | `6fdcf64` |

---

## §2. 逐輪剖析與實驗詳情 (Detailed Notes)

### R1 (`2026-12-23T20:46Z`) — `[PERF+BUGFIX]` CLI 熱路徑免載入 Bootstrap 與更新檢查快取短路

- **瓶頸根因**：`cProfile` 與分段計時顯示每次 CLI 呼叫皆在 `Bootstrap/OpenSession` 載入 `core.surface.bootstrap`（+266ms）並於尾端 `_maybe_emit_update_notice` 載入 `core.packaging.installer`（+134ms），且 `try_fast_hot_invoke` 重複呼叫 `compile_tasks_index(CoreSystemModule)` 與二次掃描 `WorkspaceTasksIndexCache`。
- **實作摘要**：
  - 新增 `core/surface/cli/fast_session.py`（`FastHotCliSession` / `wrap_fast_hot_cli_factory`），保持 `core.surface.cli.__all__` 與 Living Spec 1:1 零變動；由 `entrypoint.py` 對註冊工廠自動包裝並綁定已解析 `task_entry`，熱 RPC 命中即直接通訊不匯入 `bootstrap`；`COLD_ONLY` / 離線 / 失敗自動回退委派工廠。
  - `entrypoint.py:_maybe_emit_update_notice` 先讀 `.cache/core/update_check.json`，12 小時內且無候選更新與宿主漂移時直接返回，零 `packaging.installer` 匯入。
  - `[BUGFIX @ _meta/sub_module_design/core_v2_module_specs/surface/bootstrap.md]`：`core/surface/bootstrap/space_sync.py` 移除過期 `_SpaceNotifyRpcEnvelope`（攜帶非法頂層欄位 `is_internal_trigger` 導致 `codec_validation_failed`），改用標準 `DaemonRpcInvokeEnvelope`，修復 `core.space.on_dynamic_mutated` 冷寫通知熱 Daemon 失敗。
  - 同步將 Phase 1 `database.py` 全域參照表重構為 `_OpenDbPathState` 私有單例類並頂層條件匯入 `fcntl`，100% 通過 `TestCoreArchitecture`。
- **決策**：`KEEP`（全指令族穩定提速 **23.6%–30.9%**，約省 **285–357ms/次**）。

### R2 (`2026-12-23T21:02Z`) — `[PERF+BUGFIX]` AST 非程式碼域增量定向重鏈、空邊檔去重與 O(1) Status 快取

- **瓶頸根因**：
  1. 修改 Markdown 標題或增刪 `.md` 檔時 `sync_engine.py` 落入 `contract_relink`，載入全倉 2,238 檔 / 50,211 符號 / 241,824 邊並重跑全 4-Pass Link（`WriteTx = 5,504ms`），且 `write_edges_diff` 因 440 個零邊檔不在 `prev_fps` 而無謂執行 440 次 `DELETE`。
  2. `ast.status` 每次皆在 `ReadSnap` 執行 241k 邊 `COUNT(*)` 與 6 次 `COUNT(DISTINCT s.symbol_id)`（100.7ms）並對 10 個 tree-sitter 語法包重跑 `find_spec`（~100ms）。
- **實作摘要**：
  - `ast_engine/store.py` & `sync_engine.py`：新增 `is_pure_non_code_delta`、`find_non_code_affected_referrers`、`load_file_records_by_paths`，純非程式碼域（無 imports、無 folded_groups/import_bindings）變更僅重鏈異動檔與受影響 `REFERENCES` 引用檔，並補強 `load_body_only_context` 對相對/後綴 `ref_files` 符號載入，保持與全量 `--rebuild` 100% 數學等價。
  - `ast_engine/store.py:write_edges_diff`：跳過 `not rows and fp not in prev_fps and fp not in force_files`（440 無謂重寫歸零）。
  - `ast_engine/store.py` / `sync_engine.py` / `engine.py`：於 `ast_meta['ast_stats_cache']` 寫入按世代校驗之計數快取（`ast.status` `ReadSnap` 100.7ms → **0.21ms**）；`grammar_registry.py` 快取 `probe_grammars()`（`Daemon/ast.status` 146.3ms → **42.4ms**）。
  - 新增回歸測試 `test_non_code_markdown_fast_relink_and_status_cache_parity`（覆蓋 heading 異動、刪除、跨檔連結失效與 rebuild 1:1 等價驗證）。
- **決策**：`KEEP`（`ast_sync_dirty1_md` **-37.6%**、標題異動 `WriteTx` **-82.3%**、`ast_status` 再降 **-12.2%**、`kdb_status` 再降 **-10.9%**）。

### R3 (`2026-12-23T21:09Z`) — `[PERF]` Knowledge-DB 增量空間表差分、精確詞項計數與向量矩陣增量修補

- **瓶頸根因**：`kdb search dirty1 cs --profile` 暴露四大浪費：(1) `coordinator.py` 每次增量同步無條件呼叫 6× `core.space.files`（1,403ms）並把全部 6 空間傳給 `ast.catch_up_sync` 重掃；(2) `repository.py:apply_stage1_delta` 每次寫入皆全表掃描 1,528,543 列 `postings` 算 `COUNT(DISTINCT term)`（382–517ms）；(3) 任何 1 檔微調使 `committed_gen` 遞增後，`HybridRetrievalEngine._get_or_load_vector_matrix` 整張丟棄 50,211×512 向量矩陣並從 SQLite 全量重載與重算 L2 正規化（~2.3s）。
- **實作摘要**：
  - `sync/coordinator.py`：非 `full_rebuild` 改由 `repo.list_indexed_files_by_space()`（1.1ms）搭配 `batch.added/modified/deleted` 增量維護 `file_to_spaces`，僅針對無水位線空間才調 `list_files`，並僅傳髒空間給 `ast.catch_up_sync`。
  - `store/repository.py`：64 檔以下增量寫入先取舊詞集，於刪舊後、插新前以主鍵索引一次查詢 `old_terms | new_terms` 殘存集合，以 $T' = T - |old \setminus still| + |new \setminus still|$ 精確 O(|delta|) 維護 `WM_TOTAL_TERMS`。
  - `store/schema.py` / `store/repository.py` / `embedding/service.py` / `retrieval/engine.py`：新增有界 `WM_VECTOR_DELTA_LOG` 水位線記錄最近 16 世代異動檔案清單，`_try_patch_vector_matrix` + `patch_normalized_matrix` 僅載入異動檔向量並原地切片拼接（全量重建、清庫或跨 128 檔自動回退全量重載）。
  - 新增回歸測試 `test_incremental_term_count_and_vector_cache_patch_parity` 驗證詞項計數與向量排序 1:1 等價。
- **決策**：`KEEP`（`kdb_search_dirty1_cs` **-70.0% / 3.34×**、`kdb_docs_check_dirty1_md` **-40.4% (-5.53s)**）。

### R4 (`2026-12-23T21:18Z`) — `[PERF]` Knowledge-DB `docs check` 預填已掃描 VFS 快取與本地 SQLite 零 RPC 符號核驗

- **瓶頸根因**：`cProfile` 顯示 `run_docs_check` 在 172 份託管文檔（3,269 `source_paths`、1,997 連結）上執行了 1,925 次 `vfs.exists()` + 1,695 次 `vfs.stat()`（觸發 43,454 次 `realpath` 與 315,333 次 `lstat`，單獨耗時 **3,559ms**），並對已存在本地 SQLite（50,211 符號 1:1 完整鏡像）的 `anchor_files`/`verify_files`/`ancestor_files` 發出 3 次跨 worker `ast.query_nodes` RPC（**1,921ms**）。
- **實作摘要**：
  - `governance/checker.py` & `module_entry.py`：`docs_check` 於剛執行完 `sync_workspace(scan_spaces=True)` 後傳入 `trust_indexed_paths=True`，以本地 `indexed_files` 與 `_build_indexed_dir_prefixes` 預填 `vfs_exists_cache`/`vfs_is_dir_cache`（未納管/已刪/失效路徑仍走 VFS 實查）；`trust_indexed_paths=False` 預設行為完整保留以相容直接調用之單元測試。
  - `governance/checker.py`：`anchor_files`、`verify_files`（`trust_indexed_paths=True`）與繼承鏈 `ancestor_files` 優先走本地 `repo.load_file_symbol_index`，僅未納管檔案回退 `ast.query_nodes` RPC。
- **決策**：`KEEP`（`kdb_docs_check_clean` **8,593.2ms → 1,818.8ms (-78.8% / 4.72×)**，172 檔 / 0 errors / 45 warnings 結果 100% 一致；累積 `kdb_search_clean` 亦降至 **1,349.0ms (-66.8%)**）。

### R5 (`2026-12-23T21:26Z`) — `[PERF]` Core 路徑原語 (`HostPath`/`SpacePath`) 與 `resolve_contained_subpath` 熱路徑精簡

- **瓶頸根因**：`SpaceRegistry.iter_raw_files`（6 空間 `WalkFiles = 251ms`）有 67.2% 耗在 `HostPath(d_ent.path)`：每次建構在 POSIX 上呼叫二次 `safe_realpath`、二次 `_validate_host_path_segments`（內含 `Path()` 與 `re.split`）與重複 UTF-8 編碼；`resolve_contained_subpath` 在逐段 `_lstat_nofollow_or_none` 驗證無 symlink 後仍對 `deepest_existing` 再呼叫 `safe_realpath`。
- **實作摘要**：
  - `core/foundation/primitives.py`：`_resolve_canonical_host_path` 於 POSIX 且 `not os.path.islink(cand_str)` 時免重複 `safe_realpath`；`HostPath.__init__` 當 `resolved_str == raw_str` 時略過重複區段校驗與 UTF-8 檢查；`_validate_host_path_segments` POSIX 免建 `Path` 與 `re.split`；`is_valid_relative_segment` / `_normalize_semantic_rel_path` / `require_pure_str` 加入 `isascii()` 與長度快篩。
  - `core/filesystem/fs/atomic.py`：`resolve_contained_subpath` 於 POSIX 已逐段驗證無 symlink 後免重複 `safe_realpath(deepest_existing)`。
- **決策**：`KEEP`（`WalkFiles` 251→**124.6ms (-50.4%)**、`kdb_docs_check_clean` 1818.8→**1413.1ms (-22.3%)**、`kdb_search_clean` 1349.0→**1216.6ms (-9.8%)**、`ast_sync_dirty1_md` 1738.1→**1216.1ms (-30.0%)**、`kdb_search_dirty1_cs` 2289.8→**1888.3ms (-17.5%)**、`kdb_docs_check_dirty1_md` 8163.5→**3488.5ms (-57.3%)**）。

### R6 (`2026-12-23T21:37Z`) — `[PERF]` Knowledge-DB 檢索熱路徑 O(1) 覆蓋率快篩、向量遮罩快取與輕量符號載入

- **瓶頸根因**：對 50,211 符號實庫執行 `cProfile` 與 Daemon 分段剖析顯示：(1) `evaluate_stage2_tolerance` 每次查詢皆執行 50k 列 `symbols JOIN symbol_vectors` (`count_missing_vectors`, 53–58ms)；(2) `search()` 重複執行 `resolve_effective_spaces`（2× `core.space.list`）、3× `ctx.load_contributes()`、`sync_workspace` 丟棄之 `read_summary()` 與尾端 `post_wms` `ReadSnap`；(3) `_build_vector_filter_mask` 每次重跑 50k 次 Python 迴圈與 `np.asarray`；(4) `load_symbols_by_ids` 替 1,006 個候選載入未使用的 `members_text`/`docstring`。
- **實作摘要**：
  - `sync/coordinator.py`：`evaluate_stage2_tolerance` 於 `phase == "idle"` 且 `WM_EMBEDDED_MODEL` 符合時以 O(1) 水位線判讀取代 50k 列 JOIN；`sync_workspace` 新增可選 `pre_resolved_spaces` 與 `skip_summary`。
  - `retrieval/engine.py` & `embedding/service.py`：`_build_vector_filter_mask` 支援 `all_files_ok` 短路、`HybridRetrievalEngine._get_vector_filter_mask` 緩存預轉 `np.bool_` 遮罩；`rank_normalized_matrix` 零拷貝直用 `np.ndarray[bool]`；複用 `sync_res.acked_ast_generation`。
  - `store/repository.py`：`load_symbols_by_ids` 支援 `include_members`/`include_docstring` 選配略讀；`lexical/bm25.py` 內聯精確比對；`module_entry.py` 單次 `ctx.load_contributes()`。
- **決策**：`KEEP`（`Worker/knowledge-db.search` **493–617ms → 316.4ms (-35.8% ~ -48.7%)**、`ReadSnap` **74.8–139.5ms → 40.3ms**、`kdb_search_md` **1198.8 → 1122.7ms (-6.3%)**、`dev check` 35/35 與 12/12 測試 PASS）。

### R7 (`2026-12-23T21:44Z`) — `[PERF]` Core `HostPath.join` POSIX 規範化快路徑與 `SpcCompiledRuleSet` 目錄規則快篩

- **瓶頸根因**：`cProfile` 顯示 `iter_raw_files`（4 空間 2,523 檔，321.9ms）仍有 62.6% 耗於 `_walk_own_entries` 呼叫 `HostPath(d_ent.path)`（觸發 61,938 次 `posix.lstat` 與 96,138 次 `is_valid_relative_segment`）；另 `SpcCompiledRuleSet` 因 `dir_only=True` 強制設 `covered=False`，導致 9 條內建 `yscb://.../**` 與 `bin/`/`obj/` 等目錄規則全落入 `_fallback` 逐檔線性比對。
- **實作摘要**：
  - `core/foundation/primitives.py`：新增私有 `_TrustedCanonicalHostPath(os.PathLike[str])` 供 `HostPath.join` 於 POSIX 單段且雙端非 symlink 時跳過重複祖先 `safe_realpath` 與祖先區段校驗（嚴守 `object.__setattr__` 僅於 `HostPath.__init__` 執行與 Living Spec 1:1 零變動）。
  - `core/filesystem/space/registry.py`：`_walk_own_entries` 改用 `cur_dir.join(d_name)` 與 POSIX `comparison_key` 直取。
  - `core/filesystem/space/rules.py`：`SpcCompiledRuleSet` 新增 `_dir_only_exact_names`、`_dir_only_rel_exact`、`_dir_only_uri_exact` 快篩表，移除 `_fallback` 冗餘走訪。
- **決策**：`KEEP`（`iter_raw_files` **321.9 → 55.0ms (5.85×)**、6 空間 `WalkFiles` **124.6 → 72.6ms (-41.7%)**、`kdb_search_clean` **1201.9 → 1104.6ms (-8.1%)**、`ast_sync_dirty1_cs` **1249.7 → 1146.2ms (-8.3%)**、`kdb_search_dirty1_cs` **1888.3 → 1777.5ms (-5.9%)**；`dev check`、`verify_repo_meta` 與 10/10 架構/空間測試全過）。

### R8 (`2026-12-23T21:49Z`) — `[PERF]` AST L0 `regions.py` 預編譯游標＋行內位元組快篩與 `query_regions` 有界快取

- **瓶頸根因**：剖析 `aw compile`（5.30s）與 `dev check --all --strict`（32.71s）發現 `ast.query_regions` 分別佔 1.97s（8 次）與 8.63s（40 次）：`regions.py` 對 87 份 Markdown 呼叫 2,485 次 `inline_parser.parse` 並每次重算查詢雜湊與新建 `QueryCursor`，且 `L0Service.query_regions` 對重複 `(lang_id, content_hash, kinds)` 零快取。
- **實作摘要**：
  - `ast/ast_engine/parsers/regions.py`：預編譯 inline `ts.Query` 與 `QueryCursor`、依 `@region.*` 宣告跳過無交集層，並於 inline 查詢僅涵蓋 `code_span`/`link_destination`/`html_tag` 時以位元組前篩跳過無 `` ` ``/`<`/`](` 之純文節點。
  - `ast/ast_engine/l0_service.py`：新增有界 512 筆 `(lang_id, content_hash, kinds)` 快取。
- **決策**：`KEEP`（87 檔 `extract_regions_from_tree` **208.7 → 136.6ms (-34.5%, 4263==4263 精確等價)**、`aw compile` **5298.8 → 4431.4ms (-16.4%)**、`dev check --all --strict` **32714.3 → 25009.0ms (-23.6% / -7.71s)**；`dev check ast --strict` & 8/8 測試全過）。

### R9 (`2026-12-23T21:54Z`) — `[PERF]` Agents-Workflow 編譯器區段精確過濾與實例級跨調用 Markdown 區段快取

- **瓶頸根因**：R8 剖析發現 `compiler.py` 呼叫 `ast.query_regions` 時未傳 `kinds`（白白序列化數千筆未用的 `list_item`/`task_checkbox`/`table`），且 `validate_module_contributes` 於 `dev check --all` 連續 5 次啟動全新空 `region_cache`，反覆經 JSON IPC 序列化與反序列化 40 批相同 Markdown 區段（8.63s + 3.23s）。
- **實作摘要**：
  - `agents_workflow/compiler.py`：改以 `_COMPILER_REGION_KINDS`（7 種編譯必用區段）精確請求。
  - `agents_workflow/ast_adapter.py` & `module_entry.py`：`begin_region_cache_scope` 支援傳入實例持有之有界 512 筆 `(sha256, kinds)` 快取，掛載於 `AgentsWorkflowModule.{compile_cmd,release_cmd,verify_markdown,validate_module_contributes}`。
- **決策**：`KEEP`（`aw compile` 熱態 **4431.4 → 795.4ms**、`dev check --all --strict` **25009.0 → 18215.1ms (-27.2% / 累積 -44.3%)**、`ast.query_regions` 於 `dev check` **8625.9 → 339.3ms (25.4×)**；`dev check` & 21/21 測試全過）。

### R10 (`2026-12-23T21:57Z`) — `[PERF]` Dev 靜態檢查引擎單次 AST 走訪、延遲推導與跨模組快取

- **瓶頸根因**：`cProfile` 顯示 `audit_python_source` 在 107 份 `core` `.py` 檔上耗時 12.8s，其中 80% 耗於每檔重複呼叫 6 次 `ast.walk(tree)`（`3.59M` 次 walk）、對 100% 檔案無條件跑 `tokenize.tokenize()`、對所有乾淨函式預跑 `_collect_comprehension_loads`（2.50s）與對每個字典字串索引呼叫 `ast.parse(..., mode="eval")`。
- **實作摘要**：
  - `dev/dev/ast_rules.py`：每檔預建單次 `all_nodes = tuple(ast.walk(tree))` 傳入各規則；`_check_symtable` 僅於命中未使用局部變數候選時延遲計算 `_collect_comprehension_loads`；`_check_type_ignore_comments` 預檢 `"ignore"` 與 `"#"`；`_extract_names_from_type_expr` 加入 `isidentifier()` 與非法註解快篩。
  - `dev/dev/checker.py`：`check_modules(--all)` 跨模組共享 `shared_top_names_cache` 與 `shared_schema_cache`。
- **決策**：`KEEP`（107 檔精確等價 `839==839`、`dev.check` self **8772.0 → 6552.5ms (-25.3%)**、`dev check --all --strict` **18215.1 → 15636.7ms (-14.2% / 2.09× vs 32.7s)**；`dev check dev --strict` & 12/12 `test_checker` PASS）。

### R11 (`2026-12-23T22:01Z`) — `[PERF]` Core `compile_module_source_contracts` 源碼指紋快取

- **瓶頸根因**：`dev check --all --strict` 剩餘 15.6s 中有 7.13s（45.6%）耗在 11 次 `core.compile_contracts` 子行程啟動（6 次來自 `dev.check`，緊接著 5 次完全相同源碼來自 `agents-workflow.validate_module_contributes`）。
- **實作摘要**：
  - `core/surface/bootstrap/{contract_compiler,factory}.py`：於 `WorkspaceKernel` 增設實例持有之有界 32 筆 `_contracts_compile_cache`，鎖外計算 `sys.executable` + `manifest.json` + `compute_dir_py_fingerprint(source_dir)` + 所有 `sdk_catalog` 兄弟模組 `sdk.py`/`sdk/` 之確定性指紋，命中即跳過子行程編譯，任何檔案異動即時失效。
- **決策**：`KEEP`（冷態 5 次重複編譯 **3344.7 → 48.4ms (69.1×)**；熱態 `dev check --all --strict` **15636.7 → 8213.1ms (-47.5% / 3.98× vs 32.7s)**；`dev check`、`verify_repo_meta` & 9/9 `test_core_architecture` 全過）。

### R12 (`2026-12-23T22:12Z`) — `[PERF]` AST 單趟視窗 `query_nodes`、去冗餘 `JOIN files` 與 noop O(1) 計數

- **瓶頸根因**：50,211 符號實庫剖析顯示 `ast.query_nodes` 單次呼叫之 `ReadSnap` 達 **85.86ms**（佔 `Daemon/ast.query_nodes` 63.7%），主因每次查詢執行雙趟全表掃描（`SELECT COUNT(*)` + `SELECT ... LIMIT/OFFSET`）、在 `since_gen is None` 仍強行 `JOIN files` 並對 100k 欄值呼叫 `LOWER()`；此外 `selector._fetch_candidate_rows` 與 `_traverse_edges_from_snapshot` 亦有未使用之 `JOIN files`，`sync_engine` noop 路徑則重掃 50k 符號與 241k 邊。
- **實作摘要**：
  - `ast_engine/engine.py`：`_query_nodes_from_snapshot` 改用單趟 `SELECT {SYMBOL_SELECT_COLS}, COUNT(*) OVER()`（`limit<=0 and offset<=0` 直接 `len(rows)`；僅 `not rows and offset > 0` 回退 `COUNT(*)`）、`since_gen is None` 省略 `JOIN files`、ASCII 查詢直接以 SQLite 預設不區分大小寫 `LIKE` 取代 `LOWER()`；`_traverse_edges_from_snapshot` 移除未用之 `JOIN files`。
  - `ast_engine/selector.py`：移除 `_fetch_candidate_rows` 未用之 `JOIN files`，`row_to_symbol_node` 對原生 `int` 欄免 `int(str(x))`。
  - `ast_engine/sync_engine.py`：noop 分支優先複用 `AstStore.load_status_stats_cache`。
  - `ast/tests/test_l1_queries_and_cli.py`：新增分頁 `limit`/`offset`/`offset>=total`/`limit=0`/ASCII 大小寫/`since_gen` 精確等價回歸斷言。
- **決策**：`KEEP`（`ReadSnap` **85.86 → 34.20ms (-60.2% / 2.51×)**、`Daemon/ast.query_nodes` **134.72 → 80.38ms (-40.3%)**、`dev check ast --strict` & 回歸測試 PASS）。

### R13 (`2026-12-23T22:17Z`) — `[PERF]` Core `DataclassCodec` 編解碼熱路徑優化（單筆快分派與跨實例備忘錄）

- **瓶頸根因**：檢視 `core/foundation/codec.py` 發現每次批次 RPC 編解碼（如 2,000 筆 `SpaceFileEntry` 耗 127.5ms）在每個 dataclass 實例上重複：(1) 重跑整樹 `_has_erased_or_open_generic_for_encode` 與逐欄 `_assert_no_forbidden_encode_hint`；(2) 逐筆搶 `cache.lock` 取 `dc_getters`；(3) 解碼逐筆重建 `known` 欄位集合；(4) 每個 `str`/`int`/`bool` 欄位皆歷經 20+ 次 `get_origin`/`JsonValue.__eq__`/`issubclass(tp, Enum)` 反射與 `s.encode("utf-8")` 配置。
- **實作摘要**：
  - `core/foundation/codec.py`：`_check_str_valid_utf8` 新增 `s.isascii()` 零配置快篩；`DcMeta` 預快取 `known_names: frozenset[str]`；`_ActiveCodecMemo` 新增 `dc_getters` 與 `valid_encode_dcs` 單次呼叫快取；`_decode_value`/`_encode_declared_value` 頂部以 `type(tp) is type` 內聯 `str`/`int`/`bool`/`float`/`None`/`_STR_VO_TYPES` 精確型別快分派；`_BARE_ENCODE_CHECKS` 上提為模組級常數；`_decode_scalar`/`_encode_scalar_typed` 將 `issubclass(tp, Enum)` 移至純量之後。
- **決策**：`KEEP`（2,000 `SpaceFileEntry` `encode` **49.66 → 6.40ms (7.76×)**、`decode` **77.86 → 55.02ms (-29.3%)**；`kdb_docs_check_clean` **1398.2 → 1252.3ms (-10.4% / 6.86× vs Step 0)**、`kdb_search_md` **1089.5 → 1031.0ms (-5.4%)**、`kdb_search_clean` **1104.6 → 1080.3ms (-2.2%)**；`dev check`、`verify_repo_meta` 與 12/12 測試全過）。

### R14 (`2026-12-23T22:23Z`) — `[PERF]` Knowledge-DB `docs check` 單趟解析、去 `PurePosixPath` 與 `status` 空間世代複用

- **瓶頸根因**：`cProfile` 顯示 `run_docs_check`（365.1ms）中約 100ms 耗於 `PurePosixPath`（`_normalize_rel_path` 2,000 次）、28ms+21ms+21ms 耗於對每份文檔重複 3 次解析 `doc_refs_json`/`source_paths_json` 與 9,807 次 `_normalize_source_path_entry`；`module_entry.py` 另在 `docs_check` 重複呼叫 `load_contributes()` 與 `resolve_effective_spaces()`，並在 `status` 已有 `ast.status` 空間世代時重複發起 6 次 `core.space.status` IPC。
- **實作摘要**：
  - `knowledge_db/governance/checker.py`：純字串實作 `_normalize_rel_path` 與 `_posix_ext_lower`（移除 `PurePosixPath`）；新增 `_ParsedDocMeta` 單趟預解 JSON 與標準化 `source_paths`；`indexed_dirs` 跨階段複用；`"[]"` 空陣列短路。
  - `knowledge_db/store/repository.py`：`load_file_symbol_index` 批次增至 500 並免多餘 `str()` 轉換。
  - `module_entry.py`：`docs_check`/`docs_list`/`index`/`status` 合併單次 `load_contributes()`，`docs_check` 複用 `pre_resolved_spaces` + `skip_summary=True`，`status` 優先複用 `ast.status` 空間世代。
- **決策**：`KEEP`（`run_docs_check` **365.1 → 280.9ms (-23.1%)**、`kdb_docs_check_clean` **1252.3 → 1220.1ms (7.04× vs Step 0)**、`Daemon/kdb.status` **142.83 → 103.19ms (-27.8%)**、`kdb_status` **873.9 → 839.0ms**；`dev check` & 13/13 測試全過）。

### R15 (`2026-12-23T22:28Z`) — `[PERF]` Core VFS `stat()`、控制面保留檢查與掛載反向路由去 `pathlib` 化

- **瓶頸根因**：`cProfile` 308 次 `vfs.stat()` 竟產生 2,536,277 次函式呼叫（235.63ms），其中 82.7% 來自：(1) `workspace_builtins.is_control_plane_reserved_path` 重複構建 `Path.parents` / `relative_to()` 觸發 58,487 次 `with_segments`；(2) `space/rules.spc_compute_rel_str` 反覆拋接 `Path.relative_to` `ValueError`；(3) `mount._match_reverse_entry_fast` 在呼叫端已驗 `has_symlink_raw_path` 後仍對所有覆蓋掛載根重複執行 `safe_realpath` 與 `Path.parts`。
- **實作摘要**：
  - `core/filesystem/space/rules.py`：`spc_compute_rel_str` 增 POSIX 純字串前綴切分快路徑。
  - `core/metadata/contributes/workspace_builtins.py`：新增 `_posix_is_proper_ancestor` / `_posix_rel_parts` / `_posix_parent_and_name`，於 `is_control_plane_reserved_path` 以零 `Path` 配置完成所有 POSIX 路徑守門判斷。
  - `core/filesystem/vfs/mount.py`：`_match_reverse_entry_fast` 增 `caller_verified_no_symlink` 旗標，由 `to_uri` 與 `iter_covering_mounts` 傳入以跳過重複根目錄 `safe_realpath` 與 `Path.parts`。
- **決策**：`KEEP`（`vfs.stat(308)` **235.63 → 117.41ms (2.01×)**、`kdb_docs_check_clean` **1220.1 → 1188.5ms (7.23× vs Step 0)**、`kdb_search_clean` **1080.3 → 1055.9ms**、`dev_check_all` 熱 min **7350.4ms (4.45× vs 32.7s)**；16/16 測試全過）。

### R16 (`2026-12-23T22:33Z`) — `[PERF]` Dev 靜態規則按函式懶走訪、型別過濾派發與 `builder.py` 剪枝掃描

- **瓶頸根因**：`cProfile` `check_single_module('core')`（8.13s）發現：(1) `_collect_comprehension_loads` 於每檔首個未使用變數候選時重走全檔所有函式（1.64s）；(2) `_check_type_ignore_comments` 對含 `"ignore"` 字串檔仍跑 `tokenize`（342ms）；(3) `audit_python_source` 對所有 AST 節點跑 15.5M 次 `isinstance`；(4) `audit_test_base_classes` 對 17 份大測試檔重跑雙次 `ast.walk`（712ms）；(5) `builder.py` 以未剪枝 `iter_entries(recursive=True)` 掃描 `__pycache__`/`.pyc`。
- **實作摘要**：
  - `dev/dev/ast_rules.py`：改為按行號僅走訪單一函式之 `_collect_fn_comprehension_loads`、`_TYPE_IGNORE_RE.search` 預篩、`_AUDIT_NODE_TYPES` + `type(node) is` 快速派發與單趟 `audit_test_base_classes`。
  - `dev/dev/checker.py` & `dev/dev/builder.py`：`_walk_source_files_pruned` 移前置 `is_excluded_rel_path` 免多餘 `vfs.stat` 並複用於 `builder.py`；測試檔以 `"unittest" in raw_text` 預篩 `audit_test_base_classes`。
- **決策**：`KEEP`（`dev check --all --strict` **7468.3 → 6569.6ms (-12.0% / 4.98× vs 32.7s)**、`dev build core --no-check` **1410.9 → 1228.4ms (-12.9%)**；17/17 測試全過）。

### R17 (`2026-12-23T22:39Z`) — `[PERF]` Core VFS 單次路徑解析複用與 Space 連結／忽略段去 `pathlib` 化

- **瓶頸根因**：R15 後 `cProfile` 308 次 `vfs.stat()`（117.41ms）顯示：(1) `ScopedVfs.{exists,stat,read_bytes}` 先由 `vfs_inspect_mount_route` 跑完 `resolve_contained_subpath`，緊接著 `route.provider.*` 又對同一 URI 重跑第二次 `resolve_contained_subpath`（51ms）；(2) `space/registry.{_has_intervening_symlink,_has_ignored_space_segments}` 仍對每次 readonly 匹配執行 `Path.relative_to()` 與 `Path / seg`（103ms）；(3) `_check_scheme_read_error` 每次重建 `root_len_by_scheme` 字典。
- **實作摘要**：
  - `core/filesystem/vfs/{provider,scoped,mount}.py`：新增內部 `vfs_{exists,stat,read_bytes}_resolved_physical` 直接複用 `route.unmasked_host_path` 執行單次 OS 操作；`UriMountTable` 預計算 `_physical_root_lens`。
  - `core/filesystem/space/registry.py`：`_has_intervening_symlink` 與 `_has_ignored_space_segments` 接受 `_explain_space_match_recursive` 已算妥之 `rel_str`，於 POSIX 以純字串走訪取代 `Path.relative_to()`。
- **決策**：`KEEP`（`vfs.stat(308)` **117.41 → 71.17ms (-39.4% / 3.31× vs pre-R15)**、`dev check --all --strict` **6569.6 → 6211.0ms (5.27× vs 32.7s)**、`aw compile` **964.8 → 928.8ms**；16/16 測試全過）。

### R18 (`2026-12-23T22:46Z`) — `[PERF]` Core RPC 線路 JSON 解析與校驗快路徑

- **瓶頸根因**：每次跨行程 RPC 訊框皆經 `strict_parse_json_object` / `validate_wire_json_object`；2,000 筆物件負載基準顯示 74.2% 時間（48.93ms / 65.95ms）耗於 `_walk_strict_json` 對每個葉節點呼叫 ABC `isinstance(..., Mapping/Enum)` 與在 `clone=False` 仍配置空 `out_map` 字典，且無 `\u` 轉義時仍二次重檢每個字串 UTF-8。
- **實作摘要**：
  - `core/foundation/primitives.py`：新增無配置 `_validate_wire_json_node` 與 `_validate_parsed_json_depth_only`（精確 `type(cur) is` 快分派）；上提 `_parse_strict_json_float` 與 `_reject_nonfinite_json_constant` 消滅閉包配置；`strict_parse_json_object` 對無 `\u` 轉義原文免二次純量重檢。
- **決策**：`KEEP`（5× `strict_parse_json_object` **65.95 → 21.45ms (3.07×)**、5× `validate_wire_json_object` **48.93 → 7.26ms (6.74×)**、`dev check --all --strict` **6211.0 → 5952.5ms (5.50× vs 32.7s)**、`kdb_docs_check_clean` **1188.5 → 1162.2ms (7.39× vs Step 0)**；12/12 測試全過）。

### R19 (`2026-12-23T23:00Z`) — `[PERF]` Knowledge-DB 增量寫入零擾動符號／倒排／向量原位保留

- **瓶頸根因**：修改大檔（如 107 符號、1,995 postings 之 `Camera2D.cs`）任一行或註解時，`apply_stage1_delta` 原先無條件刪除該檔全部 `postings`、`symbols` 與 `symbol_vectors`（107×2KB BLOB）再整批重插，於 215 MB SQLite DB 觸發 534 個散落 B-tree 頁之刪除／重插與大量 WAL 頁刷新（`WriteTx = 1,506.29ms`），且強制把未異動檔寫入 `WM_VECTOR_DELTA_LOG` 使 `_mask_cache` 失效。
- **實作摘要**：
  - `knowledge_db/store/repository.py`：新增 `_plan_incremental_symbol_diff` 比對既有 `symbols` 與 `postings`，完全一致之符號跳過 `DELETE`/`INSERT`（僅行號位移走 `UPDATE symbols SET start_line=?, end_line=?`）；向量先查輕量中繼資料（免讀 BLOB），僅刪除過期／舊模型向量並僅按需讀取需重新綁定之 `vector_blob`；`file_spaces`/`managed_docs`/`unmanaged_docs` 按差分最小化寫入；零異動時跳過 `avgdl` 與 `symbol_vectors` 全掃，`WM_VECTOR_DELTA_LOG` 上限增至 64 並僅記實質異動檔。
  - `knowledge_db/retrieval/engine.py`：`_try_patch_vector_matrix` 於 `not touched_files` 時連帶推進 `_mask_cache_tag` 保留遮罩快取。
  - `knowledge-db/tests/test_store_and_sync.py`：新增 `test_zero_churn_symbol_posting_and_vector_preservation` 驗證行號位移、註解無擾動、單檔局部改動與舊模型殘留清除之等價性。
- **決策**：`KEEP`（`Camera2D.cs` `WriteTx` **1506.29 → 15.43ms (97.6×)**、`kdb_search_dirty1_cs` **1777.5 → 1590.4ms (-10.5% / 4.80× vs Step 0)**、`kdb_docs_check_dirty1_md` **3488.5 → 2960.9ms (-15.1% / 4.63× vs Step 0)**；`dev check` & 4/4 測試全過）。

### R20 (`2026-12-23T23:10Z`) — `[PERF]` Core Worker 服務表面指紋去重與 `ConfigStore.fingerprint()` Stat 快取

- **瓶頸根因**：剖析 `kdb.search` 發現每次 `core.space.scan`/`ack_cursor` 寫入 `state.db-wal` 後，緊隨其後的 `ast.status`/`ast.catch_up_sync`/`ast.query_nodes`/`ast.parse_files` 皆因 `services.py:_stat_surface_sig()` 含 `state.db*` 且具 20ms 競態守門而觸發全量清快取重建 `ContributesAggregator`+`VfsHub`+`LocaleCatalog`（**63.15ms/次**）；且即便熱態命中，Daemon 與 Worker 每步皆呼叫 `ConfigStore.fingerprint()` 重開重算 16 份組態 SHA-256（**7.80ms/次**、704 次 `lstat`）。
- **實作摘要**：
  - `core/execution/runtime/services.py`：移除 `_stat_surface_sig` 與 `hash_workspace_surface_trees` 中多餘之 `state.db*` 監控（`SpaceRegistry.build_stateless_readonly_matcher` 本身已透過 `_make_refreshable_ro_bundle_getter` 自動感知 `state.db` 變更）；改用 `DirEntry.is_symlink`/`is_dir` 跳過 POSIX 非 `.json` 檔案之雙重 `lstat`；快取並複用 `(cur_sig, cfg_fp)`。
  - `core/metadata/config/matrix.py`：`ConfigStore` 新增受 `_guard` 與 20ms 競態守門保護之 `_compute_fp_stat_sig_locked` / `_cached_fp_val` 快取，寫鎖出口與 `reload()` 即時失效。
  - `core/metadata/contributes/surface_helpers.py`：`hash_json_dir_shallow` 與 `_hash_module_json_tree_bounded` 在 POSIX 免重複 `is_symlink_or_reparse` 並前置過濾 `.json`。
- **決策**：`KEEP`（`ConfigStore.fingerprint()` **7.80 → 0.126ms (61.9×)**、`worker _for_module` **63.15/9.90 → 1.016ms**、`kdb_search_dirty1_cs` **1590.4 → 1332.9ms (-16.2% / 5.73× vs Step 0)**、`kdb_docs_check_dirty1_md` **2960.9 → 2349.4ms (-20.7% / 5.83× vs Step 0)**、`ast_sync_dirty1_md` **1380.2 → 1134.4ms**、`ast_find` **857.9 → 815.0ms**、`kdb_status` **839.0 → 802.7ms**、`ast_status` **806.6 → 780.7ms**；全部非 symlink 測試 PASS）。

### R21 (`2026-12-23T23:14Z`) — `[PERF]` Knowledge-DB 同符號原位更新與 `postings` 詞項級差分

- **瓶頸根因**：`kdb docs check` 修改 Markdown 單行（如文末增註解）時，該章節符號之 `docstring` 改變 1 行，R19 仍將該章節視為過期符號刪除再重插全部 ~1,100 筆 `postings` 跨散落 B-tree 頁，造成 `WriteTx = 1,333.90ms`。
- **實作摘要**：
  - `knowledge_db/store/repository.py`：`_plan_incremental_symbol_diff` 升級回傳 `_IncrementalSymbolDiffPlan`——凡 `symbol_id` 仍存於同檔即保留 `sym_rowid` 原位 `UPDATE symbols`，並對其 `postings` 執行精確詞項集合差分（僅 `DELETE` 消失詞、`UPDATE` 詞頻異動詞、`INSERT` 新增詞；未異動詞項零 B-tree 寫入），並將 `removed_diff_terms`/`added_diff_terms` 併入精確 `WM_TOTAL_TERMS` 更新；僅在符號長度欄有異動或增刪符號時才重算 `avgdl`。
  - `knowledge-db/tests/test_store_and_sync.py`：擴充 `test_zero_churn_symbol_posting_and_vector_preservation` 驗證原位修改（`sym_rowid` 不變、詞頻更新、舊詞清除、新詞寫入）與刪增符號之 1:1 詞項等價性。
- **決策**：`KEEP`（`kdb_docs_check_dirty1_md` `WriteTx` **1333.90 → 5.28ms (252.6×)**、單次剖析 **3218.1 → 1874.6ms (-41.7%)**、中位數 **2349.4 → 1860.3ms (7.36× vs Step 0)**；`dev check` & 4/4 測試 PASS）。

### R22 (`2026-12-23T23:22Z`) — `[PERF]` Dev `type_expr_cache` 與 `is_excluded_rel_path`（無收益回滾）

- **瓶頸根因**：嘗試替 `dev check` 加速字串型別註解解析與排除規則比對（原構想改寫 `ast.walk` 免 `iter_child_nodes` 因觸碰 `FORBIDDEN_DYNAMIC_REFLECTION` 而收手）。
- **實測結果**：`dev check --all --strict` 實測中位數 `6115.8 → 6200.7ms`，無淨收益。
- **決策**：`REVERT`（已完整回滾 `dev` 並重裝原版 `@build`，連續非 `KEEP` 計數 `1/5`）。

### R23 (`2026-12-23T23:28Z`) — `[PERF]` Core VFS 讀／存在／覆蓋掛載熱路徑消滅 23 次重複祖先 `lstat`

- **瓶頸根因**：`cProfile` 5 次 `aw.compile_cmd` 暴露 99,883 次 `posix.lstat`（每 1 次 `vfs.read_bytes` 執行約 35 次 `lstat`）：`vfs_inspect_mount_route` 剛經 `resolve_contained_subpath` 驗證全程無連結後，`_check_scheme_read_error` 呼叫 `iter_covering_mounts` 又重走一次 11 層 `has_symlink_raw_path`，接著 `vfs_read_bytes_resolved_physical` 呼叫 `read_nofollow_regular_bytes` 再重走第三次 11 層 `has_symlink_raw_path`。
- **實作摘要**：
  - `core/filesystem/vfs/mount.py`：新增內部 `vfs_iter_covering_mounts_verified` 供已核驗實體路徑免重走 `has_symlink_raw_path`。
  - `core/filesystem/vfs/provider.py`：`vfs_exists_resolved_physical` 改為單次 `os.lstat`；`vfs_read_bytes_resolved_physical` 於 POSIX 改以 `os.lstat` + `os.open(O_RDONLY|O_NOFOLLOW)` + `os.fstat` `ino/dev` 一致性直讀，免重走祖先鏈並維持同等安全邊界。
  - `core/filesystem/vfs/scoped.py`：`_check_scheme_read_error` / `_check_scheme_write_error` 於終端為 `PhysicalDirectoryProvider` 時改用 `vfs_iter_covering_mounts_verified` 並複用 `vfs_physical_mount_root_lens`。
- **決策**：`KEEP`（5× `aw.compile_cmd` **264.3 → 164.5ms (-37.8% / 1.61×)**、`aw compile` CLI **934.6 → 900.0ms**、`dev check --all --strict` **6115.8 → 5899.6ms (5.55× vs 32.7s)**、`kdb_docs_check_clean` **1164.3 → 1138.9ms (7.55× vs Step 0)**；連續非 `KEEP` 歸零 `0/5`）。

### R24 (`2026-12-23T23:36Z`) — `[PERF]` AST 增量同步零擾動符號／邊差分與 O(1) 統計快取

- **瓶頸根因**：`ast sync` 修改單一 C# 檔（108 符號、122 邊之 `Camera2D.cs`）時 `WriteTx` 達 **411.91ms**，主因：(1) `upsert_file_and_symbols` 無條件執行 `DELETE FROM symbols` + 重插全部 108 列（觸發 8 張索引重寫與 `folded_groups` 級聯）；(2) `write_edges_diff` 因 `force_files` 跳過比對，對完全未變的 122 條邊強行 `DELETE` + 重插（3 張索引）；(3) `save_status_stats_cache` 每次重跑 50k 符號 `JOIN` 與 241k 邊計數（~63ms）。
- **實作摘要**：
  - `ast/ast_engine/store.py`：`upsert_file_and_symbols` 改比對既有符號 22 欄，完全一致零寫入、同 `symbol_id` 修改走原位 `UPDATE`（免 `folded_groups` 級聯刪除），僅增刪實質異動符號；`write_edges_diff` 對 `force_files` 先核對既有邊元組，完全一致即跳過寫入；新增 `save_status_stats_cache_incremental` 於 `body_only` 增量以 O(1) 差分維護 `ast_stats_cache`。
  - `ast/ast_engine/sync_engine.py`：`body_only` 路徑彙總符號與邊計數差分並呼叫 `save_status_stats_cache_incremental`（快取未命中或 `file_spaces` 異動自動回退全掃）。
- **決策**：`KEEP`（`Camera2D.cs` `ast.sync` **689.3 → 465.4ms (-32.5%)**、`ast_sync_dirty1_cs` **997.1 → 952.0ms (2.67× vs Step 0)**、`kdb_docs_check_dirty1_md` **1860.3 → 1477.5ms (-20.6% / 9.27× vs Step 0)**；`dev check` & 13/13 測試 PASS）。

### R25 (`2026-12-23T23:40Z`) — `[BUGFIX]` Core `OneShotVenvHost` 冷回合 Tier 1 源碼中途修改未重載修復

- **根因**：地毯式掃蕩 `test_surface_cli_e2e_bootstrap.py` 暴露 `test_cli_bootstrap_and_obs_group` 失敗（`Expected v2-live after mid-turn edit, got 'v1-live'`）。追溯 `git log` 發現 `1463c07c` (`sub_07-sub_10`) 將原屬 `HotWorkerPool`（具 `_group_epochs` 重載世代守門）之零磁碟 I/O `boot_meta_key` 短路誤植至無世代守門之 `OneShotVenvHost._acquire_turn_handle`，致使冷回合中磁碟 `.py` 變更永遠繞過 `_compute_group_desc_fingerprint`。
- **實作摘要**：
  - `core/execution/runtime/worker_pool.py`：`OneShotVenvHost._acquire_turn_handle` 恢復於查表前計算 `target_fp = _compute_group_desc_fingerprint(...)` 並核對 `fast_entry.handle.boot_fingerprint == target_fp`，確保冷回合源碼變更必優雅淘汰舊 Worker 並執行 `on_init` closer（熱 Daemon `HotWorkerPool` 之 epoch 快路徑零影響）。
- **決策**：`KEEP`（`dev check core --strict`、`verify_repo_meta` 與 `test_surface_cli_e2e_{bootstrap,launcher}` **2/2 PASS**；其餘 `core` E2E 掃蕩 `test_surface_cli_e2e_{core_a,lifecycle}`、`test_rc_e2e_{a,b}` 含獨測 `rc05` 全數 PASS）。

### R26 (`2026-12-23T23:51Z`) — `[PERF]` Agents-Workflow 編譯器 VFS 直讀去重與 ASCII 偏移快路徑

- **瓶頸根因**：`compile_workspace_bundle` 每次編譯對 27 支 Skill、語系檔、references/scripts/assets/standards/templates 與 entry 投影皆先呼叫 `vfs.exists` 再 `vfs.read_text`，且每支 Skill 無論是否含 `references`/`scripts`/`assets` 皆重跑 3 次 `vfs.exists` + `iter_entries`（~160 次多餘 VFS 路由探測），加上 `_run_stage_batch` 對每個巨集反覆切出 `text[:start_char].encode("utf-8")`。
- **實作摘要**：
  - `agents-workflow/agents_workflow/compiler.py`：`_run_stage_batch` 加入 `text.isascii()` 快路徑免前綴編碼且於 `not regs` 時略過區段查找；`compile_workspace_bundle` / `_load_locale_key_sets` / `_compile_skill_companions_and_other_tiers` 全面改採直讀捕獲 `FileNotFoundError`、單次 `iter_entries(sspec.source)` 預判子目錄、`active_groups` 外快取檔案內容並對 `standard://` 投影直接複用已讀原文。
- **決策**：`KEEP`（`dev check --all --strict` **5899.6 → 5760.5–5782.0ms (min 5511.3ms / 5.68× vs 32.7s)**；`dev check` & 35/35 測試 PASS；註：R26 當下單項 `compile_cmd` 內嵌腳本因 `-O` 略過 `assert` 已更正改以 R27 `--profile` 實測之真實 `DaemonRPC` 口徑呈現）。

### R27 (`2026-12-23T23:57Z`) — `[PERF]` Core VFS `iter_entries` 均勻可讀子樹快路徑與目錄走訪加速

- **瓶頸根因**：`cProfile` `ScopedVfs.iter_entries(module.source://core, recursive=True)`（308 項，38.08ms）暴露 **79.2%（300ms / 379ms）** 耗於 `_filter_readable_entries` 對每個子項重跑 `vfs_inspect_mount_route`（`resolve_contained_subpath` + `safe_realpath`）與 `_match_reverse_entry_fast`（19,467 次），即使該目錄子樹完全無子掛載且涵蓋掛載對所有子孫恆為可讀；另 `PhysicalDirectoryProvider.iter_entries` 對每檔重算 `os.path.relpath`/`Path()` 並於 POSIX 重跑 `is_symlink_or_reparse`。
- **實作摘要**：
  - `core/filesystem/vfs/mount.py`：新增 `vfs_has_strict_submount_under` 以 O(#mounts) 純字串前綴判斷子樹是否含嚴格子掛載。
  - `core/filesystem/vfs/scoped.py`：新增 `_is_uniform_readable_physical_subtree`，僅於無子掛載、不含內核禁讀子樹掛載、非 `yscb`/`yscb.host` 根且無單獨 `yscb` 覆蓋時免跑 `_filter_readable_entries`（其餘路徑 100% 保留逐項過濾）。
  - `core/filesystem/vfs/provider.py`：`PhysicalDirectoryProvider.iter_entries` 於 POSIX 免 `ent.is_symlink()` 後二次 `is_symlink_or_reparse`、非遞迴免 `safe_realpath(root)`、遞迴改按目錄預計算 `dir_sub_prefix` 免逐檔 `os.path.relpath`/`Path()`。
- **決策**：`KEEP`（`iter_entries(core, rec=True)` **38.08 → 3.57ms (10.67× / -90.6%)**、5× `aw compile` `DaemonRPC` **164.5 → 120.3ms (-26.9%, min 116.4ms)**、`aw compile` CLI **900.0 → 881.4ms (min 861.1ms)**、`dev check --all --strict` **5782.0 → 5524.5ms (min 5490.4ms / 5.92× vs 32.7s)**、`dev build core --no-check` **1202.5 → 1168.8ms**；25/25 非 symlink 架構與 VFS 測試 PASS）。

### R28 (`2026-12-24T00:08Z`) — `[PERF]` AST `body_only` 增量同步精準化型別 BFS 與純非程式碼快路徑

- **瓶頸根因**：剖析 `docs/README.md` 單檔修改觸發 `AST Sync [body_only]`（561.8ms、`WriteTx = 345.85ms`）發現：`load_body_only_context` 無條件以 `cand_names` 命中的所有類別（含 Markdown 內文提及之 C# 類別名）為起點，執行最多 16 跳 `folded_groups` + `inherits` + 遞迴欄位 `type_expr` BFS，載入數千個無關型別與成員並對外部 `http://` URL 跑 `LIKE` 掃描、對無 `#anchor` 引用檔全載符號，再交由 `run_body_only_link` 跑 `_pass3_type_dag_and_fields`。
- **實作摘要**：
  - `ast/ast_engine/store.py`：`load_body_only_context` 區分純非程式碼髒檔（略過 `import_bindings`/`folded_groups`/BFS），程式碼髒檔改僅以髒檔型別、直接匯入型別與 1 跳基底／欄位型別為種子並移除多跳欄位遞迴擴展；排除含 `://` 之外部 URL 並僅對帶非行號 `#anchor` 之引用檔載入符號。
  - `ast/ast_engine/linker.py`：`run_body_only_link` 於純非程式碼髒檔跳過 `_pass3_type_dag_and_fields`。
- **決策**：`KEEP`（`docs/README.md` `AST Sync [body_only]` **561.8 → 261.3ms (-53.5% / 2.15×)**、`WriteTx` **345.85 → 52.70ms (6.56×)**、`ast_sync_dirty1_md` **1134.4 → 1040.7ms (min 977.9ms)**；`dev check` & 17/17 測試 PASS，並完成 `ast` 41/41 + `kdb` 30/30 全量掃蕩）。

### R29 (`2026-12-24T00:15Z`) — `[PERF]` Core 微內核 `CreateKernel` 與 `ModuleDatabase` 開庫熱路徑瘦身

- **瓶頸根因**：`daemon status --profile` 與 `cProfile(WorkspaceKernelFactory.create)` 暴露 `CreateKernel`（245.39ms）兩大非預期浪費：(1) `_stg_checkpoint_residual_wal_on_open` 檢查 `os.path.exists(f"{base}-shm")` 於剛開啟 WAL DB 後恆為 `True`，導致每次開庫無條件執行 `PRAGMA wal_checkpoint(TRUNCATE)` 並關檔重開（**70.42ms**），且 `_stg_bootstrap_and_migrate` 在版本已最新時仍先拿 `BEGIN IMMEDIATE`；(2) `_compile_all_spaces` 對 19 個空間重複呼叫 521 次 `resolve_contained_subpath` + `safe_realpath` 解析相同內建 URI，且 `ScopedVfs.try_get_physical_path` 與 `_resolve_uri_safe` 雙重解析同一路徑。
- **實作摘要**：
  - `core/filesystem/storage/database.py`：`_stg_bootstrap_and_migrate` 前置免鎖版本快查；`_stg_checkpoint_residual_wal_on_open` 僅於非空 `-wal`（`st_size > 0`）時執行截斷與重開（無主殘留 `-shm` 已由開庫前 `acquire_and_clean` 清理）。
  - `core/filesystem/space/registry.py`：`_audit_and_bind_space_uri` 一併回傳已解析 `HostPath` 供 `_resolve_uri_safe` 複用；`_compile_all_spaces` 加入單次編譯局部 `uri_resolve_cache` 與 `dep_payload_cache`。
  - `core/filesystem/vfs/scoped.py`：`try_get_physical_path` 於具 `PHYSICAL_PATH` 時直接回傳 `route.unmasked_host_path`。
  - `core/surface/bootstrap/contract_compiler.py`：`persist_core_disk_index_if_present` 合併雙重讀取並於非磁碟核時提前返回。
- **決策**：`KEEP`（`SpaceDb/Migrate` **70.42 → 0.07ms (1,006×)**、`SpaceDb` **90.17 → 3.45ms (26.1×)**、`CreateKernel` **245.39 → 141.64ms (-42.3% / 1.73×)**、`daemon_status` **1208.8ms (min 1194.6ms)**；26/26 測試 PASS）。

### R30 (`2026-12-24T00:23Z`) — `[PERF]` Knowledge-DB 檢索候選水合前置過濾與 BM25 計分熱路徑優化

- **瓶頸根因**：`profile_kdb_search.py` 暴露 `HybridRetrievalEngine.search` 將全部 1,000 筆向量候選送入 `repo.load_symbols_by_ids`（6 批次 SQLite 查詢 + `file_spaces` 查詢，~11.6ms），卻緊接著於 `fuse_rrf_rankings` 丟棄約 95% 低於 `VECTOR_ONLY_COSINE_MIN (0.70)` 之純向量候選；另 `score_bm25_candidates` 對每筆候選預先計算未使用欄位分母並重複呼叫 `_PUNCT_STRIP_RE.sub` 與 `frozenset`。
- **實作摘要**：
  - `knowledge_db/retrieval/engine.py`：在 `load_symbols_by_ids` 前即濾除 `cos < VECTOR_ONLY_COSINE_MIN` 且未入選 BM25 之向量候選，並傳入 `vec_cache.file_spaces_map`。
  - `knowledge_db/store/repository.py`：`load_symbols_by_ids` 批次增至 900 並支援 `preloaded_file_spaces` 跳過重複 SQL。
  - `knowledge_db/lexical/bm25.py`：預乘 `q_idf`/權重、按需延遲計算欄位分母、免重複 `frozenset` 與 ASCII 字母數字識別符免正則置換。
- **決策**：`KEEP`（`KeyCombo` `load_symbols_by_ids` **11.67 → 0.56ms (20.8×, 1,017→25 筆)**、`事件匯流排 md` **11.49 → 1.52ms (7.56×)**、`score_bm25_candidates` **14.0 → 12.4ms (-11.4%)**、`kdb.search` `ReadSnap` **20.78 → 16.54ms (-20.4%)**；16/16 測試 PASS）。

### R31 (`2026-12-24T00:29Z`) — `[PERF]` Dev 靜態規則引擎直訪 AST、單次 `get_symbols()` 與按需型別註解解析

- **瓶頸根因**：`cProfile` 全 6 模組 250 份 `.py` 檔靜態檢查（5.63s）暴露 4 大瓶頸：(1) `ast.walk(tree)` 觸發 336 萬次 `iter_fields` 與 203 萬次 `getattr`（2.43s）；(2) `audit_test_base_classes` 對 11 份大測試檔跑完整 `ast.walk`（0.57s）；(3) `_check_symtable` 每作用域呼叫兩次 `table.get_symbols()` 重複配置 15.5 萬次符號物件（0.46s）；(4) `_collect_used_names` 對 3.6 萬個一般下標（`row[0]`、`d["k"]`）無條件執行 `_extract_names_from_type_expr`，引發 638 次多餘 `ast.parse(mode="eval")`。
- **實作摘要**：
  - `dev/dev/ast_rules.py`：新增靜態直訪 `_collect_audit_nodes_fast`（零 `getattr`/`__dict__`，冷門節點回退 `ast.iter_child_nodes`，並以 `_HAS_TYPE_PARAMS` 相容 Python 3.11+）；`audit_test_base_classes` 改用純語句區塊堆疊；`_check_symtable` 複用單次 `syms = table.get_symbols()`；`_collect_used_names` 僅在仍有未命中頂層匯入時才掃描型別註解與合法型別下標。
- **決策**：`KEEP`（250 檔 AST 審計 **2563.5 → 2051.5ms (1.25× / -512ms, 888==888 零誤差)**、`dev check --all --strict` **5524.5 → 5059.3ms (-8.4% / min 5041.0ms / 6.47× vs 32.7s)**；12/12 `test_checker` PASS）。

### R32 (`2026-12-24T00:34Z`) — `[PERF]` AST 內建解析器與 Markdown 後處理進程內自派發

- **瓶頸根因**：`docs/README.md` `ast sync --profile` 顯示 `L0Service` 對自身實作之 `ast.refine_markdown`（以及 `ast.parse_html`/`ast.parse_css`/`ast.parse_spice`）一律經 `ctx.call` 走 `Worker → Daemon → 同 Worker` 跨進程 RPC 序列化整顆 `FileSymbolGraph`（單檔即多出 **22.84ms**），且 `refine_markdown_items` 對不含連結與反引號之純文字行仍逐行配置 `Span` 並執行雙重正則。
- **實作摘要**：
  - `ast/ast_engine/l0_service.py`：比照 `agents-workflow` 內建巨集直派模式，對 4 支 `ast` 自有純函式改走進程內直呼，第三方 `parser_task`/`post_parse_tasks` 維持 `ctx.call`。
  - `ast/ast_engine/parsers/custom_parsers.py`：`refine_markdown_items` 新增 `"]("` 與 `` "`" `` 行級快篩並延遲計算 `Span`/`bisect`。
- **決策**：`KEEP`（`ast.refine_markdown` RPC 22.84ms 歸零、`docs/README.md` `Daemon/ast.outline` **14.94ms**、`kdb_search_dirty1_cs` **1281.5ms (min 1067.7ms / 5.96× vs Step 0)**、`kdb_docs_check_dirty1_md` **1456.5ms (9.40× vs Step 0)**；7/7 測試 PASS）。

### R33 (`2026-12-24T00:37Z`) — `[PERF]` Dev 內容定址 Python AST 審計快取與外掛檢查器預載

- **瓶頸根因**：`dev check --all --strict --profile` 顯示 `dev.check Self` 仍佔 **3,471.12ms**（佔總耗時 70%+），熱常駐 Daemon 下連續執行 `dev check` 時仍對全部 250 份未變動之 `.py` 檔重複執行 `ast.parse`、`symtable.symtable` 與 AST 靜態規則掃描，且每個模組獨立呼叫一次 `ctx.load_contributes()` 查詢外掛 `check_validators`。
- **實作摘要**：
  - `dev/module_entry.py`：於 `DevModule` 實例（符合實例擁有原則、零模組級全域可變快取）增設 512 筆有界 `_py_audit_cache` 並傳遞至 `check_modules`／`check_module`。
  - `dev/dev/checker.py`：以 `(rel_posix, blake2b-128(raw_bytes), is_core_source, is_test_file)` 為鍵快取套用 `policy`/`ignore` 前之純 `tuple[CheckFinding, ...]`（徹底免 mtime 競態且對動態 `policy`/忽略規則變更 100% 透明）；`check_modules(all=True)` 預載單次 `ctx.load_contributes()` 並共用 `check_validators` 列表；預先拆分 `rel_parts` 與單次 `vfs.stat`。
- **決策**：`KEEP`（`dev check --all --strict` **5059.3 → 1915.2ms (-62.1% / 2.64×, min 1814.0ms / 17.1× vs pre-R8 32.7s)**、`dev.check Self` **3471.12 → 313.15ms (11.1×)**；`dev check dev --strict` & 12/12 `test_checker` PASS）。

### R34 (`2026-12-24T00:46Z`) — `[PERF]` Core `SpaceScanner` 與 `SpaceRegistry` 6 空間掃描熱路徑 2.72× 提速

- **瓶頸根因**：`cProfile` `yslib.net` 6 索引空間 `SpaceScanner.scan()`（`62.68ms/輪`、5 輪 218.5 萬次呼叫）暴露四大開銷：(1) `_compute_space_rel_path_fast` 經 `SpacePath.parse` 對每檔重驗 5 層祖先段（76,395 次 `is_valid_relative_segment` = 191ms）；(2) `HostPath.join` 對全部未變更檔建 `Path` 並跑 30,200 次 `os.path.islink`（188ms），而 `SpaceScanner` 對快取命中檔完全不需 `HostPath`；(3) `_fast_build_candidate_coords` 與 `_fast_is_control_plane_reserved` 對同目錄檔案重複切字串與比前綴（149ms），且未命中檔仍先跑 `d_ent.stat()`；(4) `_read_stored_files` 逐列呼叫 8.1 萬次 `_col_str`/`_col_int`（68ms）。
- **實作摘要**：
  - `core/filesystem/space/registry.py`：新增 `SpcScanFileEntry` 與 `spc_iter_scan_files`；`_walk_own_entries` 於目錄層預計算 `cur_d_coords`、`cur_cp_fast_safe`（遠離 `yscb`/`host`/`proj` 根時降為 `d_name == '.git'`）與 `cur_rel_dir_prefix`（單檔僅驗 `d_name` 1 次），將 `d_ent.stat()` 移至規則命中後，POSIX 免建 `HostPath`/`SpacePath`（`_evaluate_space_file_set` 薄包裝共用同一掃描引擎）。
  - `core/filesystem/space/scanner.py`：改呼叫 `spc_iter_scan_files`，僅對異動/Racy 檔延遲建 `HostPath`；`_read_stored_files` 加入純 ASCII 內聯型別快驗；`_scan_locked` 提升不變條件並在全數快取命中且長度相等時 O(1) 直接返回。
  - `core/filesystem/space/rules.py`：`SpcCompiledRuleSet.matches_fast` 以迴圈取代生成器配置並反向先測檔名副檔名。
- **決策**：`KEEP`（6-space 掃描 **62.68 → 23.03ms (2.72× / -63.3%)**、`kdb_search_clean` **1000.0ms (min 976.8ms)**、`kdb_search_md` **988.9ms (首次破秒)**、`kdb_docs_check_clean` **1101.9ms (7.80× vs Step 0)**；25/25 非 symlink 架構與 VFS/Space 測試 PASS）。

### R35 (`2026-12-24T00:57Z`) — `[PERF]` Agents-Workflow 編譯器巨集解析快路徑、O(1) 任務索引與唯讀 `module://` 實例快取

- **瓶頸根因**：`dev check --all --strict --profile` 顯示 `agents-workflow.validate_module_contributes`（5 次呼叫）佔 `Daemon/dev.check` 之 **63.0%**（`728.77ms`、Self `609.39ms`）。熱態 `cProfile` 暴露四大瓶頸：(1) `macro_parser.py` 逐字元解析字串字面值（27.5 萬次 `list.append`）並從偏移 0 重算行號與位元組偏移（`180ms`）；(2) 5 輪連續驗證重複讀取未變更之唯讀 `module://` 資產（741 次 `open`+`fstat`、4 萬次 `lstat`）；(3) `_collect_dir_children` 先逐檔 `vfs.stat` 再讀檔（`82ms`）；(4) `eval_macro_task` 每次線性掃描 `tasks.index.json`（`82ms`），`_compute_rel_posix` 重複建 `PurePosixPath`（`101ms`）。
- **實作摘要**：
  - `agents_workflow/_vfs_cache.py` & `module_entry.py`：新增 `AgentsWorkflowModule` 實例持有之有界 `ModuleVfsCache`（僅快取嚴格唯讀 `module://` 並以實體根隔離，於 `on_workspace_reloaded`/`on_config_changed`/`on_module_removing` 即時清空，絕不快取 `module.source://` 等動態空間）。
  - `agents_workflow/macro_parser.py`：`_parse_string_literal` 增無跳脫 `str.find` 快路徑；`parse_macro_invocations` 改增量維護行號與 UTF-8 位元組偏移（ASCII 零編碼）。
  - `agents_workflow/builtins_macros.py`：新增 `tasks_by_id_cache`（O(1) 查表）與 `skill_subpath_cache`，`_compute_rel_posix` 改純字串分割去 `PurePosixPath`，全數 `module://` 探測改走快取助手。
  - `agents_workflow/compiler.py`：以 `_read_dir_children_text`/`_read_dir_children_bytes` 直讀跳過目錄取代 `_collect_dir_children` 逐檔 `vfs.stat()`，並於編譯各階段透傳新快取。
- **決策**：`KEEP`（`dev check --all --strict` **1915.2 → 1650.0ms (-13.8%, min 1558.6ms / 19.83× vs pre-R8 32.7s)**、`Daemon/dev.check` **1156.4 → 877.1ms**、`validate_module_contributes` Self **609.4 → 359.9ms (-40.9%)**、`aw compile` **881.4 → 830.3ms (-5.8%)**；35/35 測試 PASS）。

### R36 (`2026-12-24T01:03Z`) — `[PERF]` Core 全域飛行日誌 (`LogRotator` / `FlightLogRouter`) 與 RSS 探測熱路徑瘦身

- **瓶頸根因**：剖析發現每次 CLI 呼叫皆寫入 2~3 筆飛行日誌（`record_daily` + `record_perf`），而 `LogRotator._append_internal` 每次呼叫平均耗時 **7.15ms**：(1) `_ensure_log_parent_dir` 與 `_verify_log_target` 對每個祖先重複執行 `os.lstat` + `os.path.islink`（雙倍 `lstat`）並重複呼叫 `os.makedirs`；(2) 無條件呼叫 `_file_needs_newline_repair` 開檔／`fstat`／`seek`／`read`／關檔後又以 `os.open` 重開；(3) 連續執行 2~3 次 `os.fstat(fd)`（其中最後一次在 `in_place_keep is None` 時完全未用），於 `virtiofs` 上每次觸發 ~2.4ms 之 `FUSE_GETATTR` 往返；(4) `FlightLogRouter` 每次皆重跑 `_resolve_contained_log_subpath` 解析當日路徑。
- **實作摘要**：
  - `core/foundation/observability.py`：新增 `_is_symlink_stat` 複用已取得之 `os.lstat` 結果、跳過已存在目錄之 `os.makedirs`；`_append_internal` 改以單次 `target_st.st_size` 判斷輪替（僅於 exact 1-byte 邊界檢查尾換行）並改以 `os.lseek(fd, 0, SEEK_END)` 取代 `os.fstat(fd)`（`in_place_keep is None` 時免寫後重查）。
  - `core/foundation/profiler.py`：`FlightLogRouter` 按日快取 `daily`/`perf` 輪替器路徑（安全不變量仍由 `LogRotator._ensure_log_parent_dir` 每次逐層驗證），`_read_linux_rss_kb` 改以 `read_bytes()` + `find(b"\nVmRSS:")` 取代全檔解碼切行。
- **決策**：`KEEP`（10/10 基準全線下降 **20–63ms**：`daemon_status` **1155.4ms**、`ast_status` **749.6ms**、`ast_outline` **752.9ms**、`ast_refs` **754.5ms**、`kdb_search_clean` **937.2ms (min 908.9ms / 4.33×)**、`kdb_search_md` **964.6ms (4.06×)**、`kdb_docs_check_clean` **1068.8ms (8.04×)**；21/21 非 symlink + tmpfs 完整含 symlink `observability` 測試 PASS）。

### R37 (`2026-12-24T01:08Z`) — `[PERF]` Knowledge-DB `docs_check` 消滅無效 `ast.query_nodes` RPC 與單趟 `doc_refs` 預拆分

- **瓶頸根因**：`kdb docs check --profile` 與 `profile_docs_check.py` 暴露：(1) `_prewarm_demand_driven_sql` 雖已剛完成 `sync_workspace(scan_spaces=True)`（`trust_indexed_paths=True`），仍對不在 `indexed_files` 內之非索引檔案（如 `Directory.Build.props`、`architecture.json`）送出 `ast.query_nodes` 跨進程 RPC（**57.45ms** + 6× `core.space.status`），必然回傳 0 筆符號；(2) `doc_refs` 於 `_collect_doc_anchor_files`、`_extract_doc_backtick_refs` 與 `_validate_doc_links_and_members` 遭重掃三趟（16.8 萬次 `dict.get`、11.8 萬次 `strip`）；(3) `_is_host_absolute` 對 7,263 條普通相對路徑執行 `.strip().lower()`。
- **實作摘要**：
  - `knowledge_db/governance/checker.py`：`trust_indexed_paths=True` 時對非索引檔直接標空符號集免 `ast.query_nodes` RPC、跳過非索引目錄走訪；`_parse_doc_meta` 單趟拆分 `backtick_refs`/`link_refs`；`_is_host_absolute` 僅於 `/` 開頭或含 `:` 時展開。
  - `knowledge_db/store/repository.py`：`find_type_files_by_names` 與 `load_file_symbol_index` SQLite `IN` 批次擴大至 900 並免多餘 `str()` 轉換。
- **決策**：`KEEP`（`kdb_docs_check_clean` **1068.8 → 1020.7ms (-48.1ms, min 1007.9ms / 8.42× vs Step 0)**、`WorkerStep` **539.3 → 437.9ms (-18.8%)**、`ast.query_nodes` **0 次**、`kdb_search_md` **955.2ms**；10/10 `test_governance` PASS）。

### R38 (`2026-12-24T01:17Z`) — `[PERF]` Core CLI 單模組任務索引快速解碼與 `core` 組態單次複用

- **瓶頸根因**：`cProfile` `yscb.main(['ast', 'status'])` 暴露 `entrypoint.main()`（106ms）有兩大固定稅：(1) `WorkspaceTasksIndexCache.load_all()`（**26ms**）即使命中 `.cache/tasks.index.json` 仍反序列化全倉 5~6 模組共 178 筆 `IndexedTaskEntry`、592 次 `_validate_cli_token_seq` 與 231 筆參數規格；(2) `_load_cli_security_policy`、`_load_cli_flight_log_config`、`FastHotCliSession._is_daemon_enabled_in_config` 與 `_maybe_emit_module_drift_notice` 重複建 `ConfigStore` 並執行 6 次 `get_module_dict(core)` 磁碟讀取與兩次 `_read_live_daemon_boot_id`（~18ms）。
- **實作摘要**：
  - `core/surface/cli/index.py`：新增內部 `cli_load_index_for_argv` 於快取指紋全驗通過時僅反序列化 `argv` 首個目標模組之 1 份 `ModuleTasksIndex`（未命中、`--help` 或錯誤路徑無縫退回全量 `load_all()`），並為 `_validate_cli_token_seq` 增 ASCII 可印快篩。
  - `core/surface/cli/entrypoint.py` & `fast_session.py`：於 `_CliSecurityPolicySnapshot` 保存已讀 `core_doc`，一次讀取供安全策略、飛行日誌組態與熱 RPC 開關共用；複用 `shared_cfg_store` 與既有 `initial_boot_id`，未啟用飛行日誌時免讀 RSS。
- **決策**：`KEEP`（`kdb_docs_check_clean` **1020.7 → 992.4ms (首次破秒!! 8.66× vs Step 0)**、`ast_slice` **755.1 → 732.1ms (-23.0ms)**、`kdb_status` **791.6 → 775.4ms (-16.2ms)**、`kdb_search_md` **952.3ms (min 937.3ms)**；10/10 架構與啟動器 E2E 測試 PASS）。

### R39 (`2026-12-24T01:26Z`) — `[PERF]` Core VFS 零配置覆蓋掛載配對與路由快速查表

- **瓶頸根因**：`profile_dev_check.py`（767ms）暴露非核心模組每次 `ScopedVfs.stat`/`read_bytes`/`exists` 經 `_check_scheme_read_error` 呼叫 `vfs_iter_covering_mounts_verified` 耗時 **160ms**（其中 `_match_reverse_entry_fast` 佔 **152ms**），對已通過 `HostPath` 規範化與區段驗證之 POSIX 路徑重複執行 `str(abs_path)`、29,203 次 `<genexpr>`、67,648 次 `is_valid_relative_segment` 並構造大量用完即棄之 `SemanticUri`（僅為讀取 `(scheme, rel_path)`）；另 `vfs_inspect_mount_route` 每次仍對已驗 `SemanticUri.scheme` 重跑正則並構造雙倍別名 `SemanticUri`。
- **實作摘要**：
  - `core/filesystem/vfs/mount.py`：拆出 `_match_reverse_entry_rel_fast` 與 `vfs_iter_covering_mount_pairs_verified`，於 POSIX 已核驗無連結路徑直接切片 `cand_trimmed[len(entry.root_cmp_prefix):]` 並僅做 `"@" in rel_tail` 守門，零 `SemanticUri` 配置回傳 `(scheme, rel_path)`；`vfs_inspect_mount_route` 改直查 `table._providers.get(...)` 與單次別名 `SemanticUri` 組裝。
  - `core/filesystem/vfs/scoped.py`：新增 `_compute_effective_covering_schemes_pairs`（無中介 dict/list 配置）與 `_is_foreign_read_isolated_pair`，`_check_scheme_read_error` 與 `_is_uniform_readable_physical_subtree` 全面改跑零配置配對；`_has_git_control_segment` 增 `".git" not in low` 快速剪枝。
- **決策**：`KEEP`（`profile_dev_check.py` **767.0 → 607.94ms (-20.7%)**、`_check_scheme_read_error` **160 → 24ms (6.7×)**、`vfs_iter_covering_mount_pairs_verified` **152 → 11ms (13.8×)**、`dev check --all --strict` **1650.0 → 1564.7ms (-5.2%, min 1539.4ms / 20.91× vs 32.7s)**、`aw compile` **830.3 → 804.2ms (min 800.6ms / 6.59×)**、`kdb_docs_check_clean` **992.5ms (min 982.5ms)**；25/25 非 symlink + 5/5 tmpfs 含 symlink 完整 VFS 測試 PASS）。

### R40 (`2026-12-24T01:29Z`) — `[PERF]` Dev 預編譯忽略樣式、無 DP Glob 快路徑與快取命中免 UTF-8 解碼

- **瓶頸根因**：`profile_dev_check.py` 暴露 `dev` 靜態檢查層剩餘三大開銷：(1) `_walk_source_files_pruned` 對每筆檔案／目錄呼叫 `is_excluded_rel_path`（**61ms**、25,328 次 `fnmatch` 與 34,479 次生成器）；(2) `match_posix_glob`（**24ms**、1,091 次）對無 `**` 樣式仍配置 `PurePosixPath` 並跑二維 DP；(3) `check_single_module` 將 `SemanticUri` 轉回 `str` 再重解析、對 `.py` 檔先 `decode("utf-8")` 才查 `py_audit_cache`、對 `.md` 檔無條件 `splitlines()` 且每模組重跑一次 `validate_check_config`。
- **實作摘要**：
  - `dev/dev/discovery.py`：新增 `CompiledExcludePatterns` 與 `compile_exclude_patterns`（將單段精確名與 `*.ext` 轉為 `frozenset`/`endswith` O(1) 快路徑並維持 100% `fnmatch` 語意）；`match_posix_glob` 改純字串切分並增精確匹配與無 `**` 線性比對快路徑。
  - `dev/dev/checker.py`：`_walk_source_files_pruned` 單次預編譯排除樣式；`_check_docs_pollution` 增針串前置快篩並直傳 `SemanticUri`；`check_single_module` 改先以 `raw_bytes` 雜湊查 `py_audit_cache` 命中免解碼，並由 `check_modules` 複用單次 `validated_policy`。
- **決策**：`KEEP`（`profile_dev_check.py` **607.94 → 517.64ms (-14.9%, 函式呼叫減 33.9 萬次)**、`match_posix_glob` **24 → 8ms (3.0×)**、`dev check --all --strict` **1564.7 → 1514.8ms (min 1471.4ms / 21.6× vs 32.7s)**、`dev build core --no-check` **1168.8 → 1156.5ms (min 1149.8ms)**；`dev check dev --strict` & 17/17 測試 PASS）。

### R41 (`2026-12-24T01:34Z`) — `[PERF]` Core `SpaceRegistry` 正向入口前綴剪枝、單次 `lstat` 與唯讀匹配器順序最佳化

- **瓶頸根因**：`profile_dev_check.py` 暴露 `ScopedVfs.stat()` 呼叫 `ReadonlyPolicy.is_protected()` 耗時 **134ms**（569 次），主因：(1) `rebind_readonly_matcher_impl` 每次走訪全 19 個空間並先跑 1,138 次 `is_control_plane_reserved_path`（**38ms**）再做規則比對；(2) `SpaceRegistry.match_path` 對每筆路徑重跑 3 次 `stat`/`lstat`（`is_dir` + `is_symlink_or_reparse` + `lstat`）且未以正向閉包入口前綴剪枝，即便路徑完全落於 `core/readonly` 入口之外仍遞迴跑 `_explain_space_match_recursive`；(3) Worker 端 `_matches_ro_bundle_entry` 亦未先做前綴快篩。
- **實作摘要**：
  - `core/filesystem/space/registry.py`：於 `_SpcRegistrySnapshot` 預計算 `pos_entry_prefixes`（自身與遞迴 `pos_compose` 入口前綴閉包）；新增單次 `lstat` 之 `_probe_target_lstat_kind` 與 `_target_under_any_prefix`；`SpaceRegistry.match_path` 與 `_matches_ro_bundle_entry` 改以單次 `lstat` + 前綴剪枝直接判定 `outside_entries`/`ancestor_of_entry`（維持 100% `symlink_rejected`/`non_regular_file` 語意）並對巢狀 compose 傳遞 `prechecked_lstat=True`。
  - `core/surface/bootstrap/space_sync.py`：`rebind_readonly_matcher_impl` 依不可變 `list_spaces()` 物件身分快取 `readonly` 規格元組，並改先驗 `match_path` 命中後才驗 `is_reserved_path_fn`。
- **決策**：`KEEP`（`profile_dev_check.py` **517.64 → 477.60ms (-7.7%, 函式呼叫減 14.0 萬次)**、`is_protected` **134 → 95ms (-29.1%)**、`kdb_docs_check_clean` **992.5 → 986.0ms (新低紀錄, min 976.1ms / 8.72× vs Step 0)**；`dev check core --strict`、`verify_repo_meta`、9/9 架構測試與 5/5 tmpfs 含 symlink VFS/Space 測試全 PASS）。

### R42 (`2026-12-24T01:36Z`) — `[PERF]` Core `resolve_contained_subpath` 與 `HostPath.join` POSIX 零重覆 `realpath` 快路徑

- **瓶頸根因**：`profile_dev_check.py` 暴露 `resolve_contained_subpath`（1,263 次，**187ms**）在已完成 `root` `realpath` 核對、逐段 `validate_relative_segment` 與逐段 `os.lstat` 無連結驗證後，尾行仍呼叫 `HostPath(cur)`，於 POSIX 重跑第二次完整 12 層 `_joinrealpath`（**72ms**）與 12 段 `_validate_host_path_segments`（**103ms**）；同時 `HostPath.join` 之 `_TrustedCanonicalHostPath` 快路徑原先僅限單段參數。
- **實作摘要**：
  - `core/foundation/primitives.py`：`HostPath.join` 於 POSIX 將 `_TrustedCanonicalHostPath` 快路徑由單段擴充至任意多段合法相對片段（逐段驗無連結，含斜線／特殊片段自動退回完整驗證）。
  - `core/filesystem/fs/atomic.py`：`resolve_contained_subpath` 於 POSIX 改直接複用 `root.comparison_key`、純字串 `/` 拼接免 `os.path.join`，並以 `root.join(*cleaned)` 取代重走 12 層 `realpath` 之 `HostPath(cur)`。
- **決策**：`KEEP`（`profile_dev_check.py` **477.60 → 404.39ms (-15.3%, 函式呼叫再減 21.6 萬次)**、`resolve_contained_subpath` **187 → 105ms (-43.9%)**、`_joinrealpath` **2,622 → 1,359 次 (-52.8%)**、`dev check --all --strict` **1514.8 → 1465.3ms (min 1422.6ms / 22.33× vs pre-R8 32.7s)**；`dev check core --strict`、`verify_repo_meta`、21/21 非 symlink + 7/7 tmpfs 含 symlink 測試全 PASS）。

### R43 (`2026-12-24T01:43Z`) — `[PERF]` AST `since_gen` 兩段式索引查詢與 Knowledge-DB 增量同步零冗餘 RPC

- **瓶頸根因**：`kdb search`／`kdb docs check` 單檔髒態 `--profile` 暴露四大冗餘：(1) `ast.query_nodes(kinds=('file',), since_gen=...)` 透過 `symbols JOIN files WHERE f.file_gen > ?` 觸發 50,211 列全掃（`ReadSnap = 29.9ms`、`ast.query_nodes = 56.7ms`）；(2) `sync_workspace` 於 `current_ast_gen <= acked_ast_gen` 仍送出必空之 `ast.query_nodes` RPC；(3) 增量提交後仍對 5 個未變動空間送出無效 `ctx.spaces.ack_cursor`，且於 `skip_summary=True` 時仍於髒態結尾執行 4 表 `COUNT(*)` 之 `repo.read_summary()`；(4) `docs_check` 結尾 `_build_stored_non_plan_docs_sig` 重複呼叫 5 次 `ctx.spaces.status` 取得 `scan_batches` 已回傳之 `merkle_root`。
- **實作摘要**：
  - `ast/ast_engine/engine.py`：`_query_nodes_from_snapshot` 於 `since_gen is not None` 先掃小表 `SELECT file_path FROM files WHERE file_gen > ?`（空即短路回 `(0, ())`，≤500 檔改走 `s.file_path IN (...)` 命中 `idx_sym_file` 免 `JOIN`，零 Schema 變更）。
  - `knowledge-db/knowledge_db/sync/coordinator.py`：`SyncResult` 夾帶 `scan_batches`/`status` 已得之 `space_merkles`；`current_ast_gen <= acked_ast_gen` 免呼 `ast.query_nodes`；僅對 `from_gen == 0` 或 `from_gen < to_gen` 空間執行 `ack_cursor`；髒態路徑同樣落實 `skip_summary=True`。
  - `knowledge-db/module_entry.py`：`docs_check` 將 `sync_res.space_merkles` 傳入 `_build_stored_non_plan_docs_sig(..., pre_merkles=...)` 免重複 `ctx.spaces.status`。
- **決策**：`KEEP`（`kdb_docs_check_dirty1_md` **1447.7 → 1199.6ms (-17.1%, min 1035.8ms / 11.42× vs Step 0)**、`kdb_search_dirty1_cs` **1171.4 → 1111.4ms (首次破秒 min 995.5ms / 6.87× vs Step 0)**、`ast_sync_dirty1_cs` **924.3 → 881.7ms (2.88×)**、`ast_sync_dirty1_md` **900.7 → 895.8ms (3.32×)**、`kdb_docs_check_clean` **986.0 → 976.3ms (新低紀錄, min 961.4ms / 8.80×)**；`dev check --strict` 與 2/2 `ast` + 14/14 `kdb` 測試全 PASS）。

### R44 (`2026-12-24T01:47Z`) — `[PERF]` Core `DataclassCodec` 進程級編碼快取、`Optional` 零例外快路徑與 `_strict_json` 精確型別分派

- **瓶頸根因**：`profile_aw_validate.py` 暴露 `core/foundation/codec.py` 在熱態 RPC 編解碼佔比高達 **238ms**（`_encode_by_type` 123ms + `_decode_by_type` 115ms），四大浪費：(1) `_encode_dataclass_checked` 每次頂層編碼皆重走 `_has_erased_or_open_generic_for_encode` 全型別樹（6,700 次 = **40ms**、3.6 萬次 `get_origin`）而未查詢 `_CodecMetadataCache` 全域弱引用快取；(2) `_strict_json` 對 2.9 萬個純量先跑慢速 `isinstance(raw, Enum)` ABC 檢核再驗精確 `type(raw)`（**51ms**）；(3) `Optional[T]`（`Union[T, None]`）於值為 `None` 時仍走 `_first_match` 先對 `T` 拋出並捕獲 `YscbError` 再回退 `NoneType`（1,214 次 = **74ms**）；(4) 裸非泛型 `@dataclass` 與 `dict` 欄位反覆呼叫 `typing.__eq__` 比對 `JsonValue`。
- **實作摘要**：
  - `core/foundation/codec.py`：`_CodecMetadataCache` 新增 `valid_encode_dcs: WeakSet`（同步於 `evict_module_prefix` 驅逐、排除 `.<locals>.` 與不可快取循環型別），`_encode_dataclass_checked` 優先命中 `valid_type_schemas`/`valid_encode_dcs`；`_strict_json`/`_strict_json_object` 改 `type(raw)` 精確快分派與 `isascii()` 內聯；`_decode_value`/`_encode_declared_value` 新增 `Optional[T]` 零例外短路與非泛型 `@dataclass`/`dict` 精確分派。
- **決策**：`KEEP`（`profile_aw_validate.py` **1019.85 → 926.13ms (-9.2%, 函式呼叫減 31.4 萬次)**、`_encode_by_type` **123 → 63ms (1.95×)**、`_strict_json` **51 → 26ms (1.96×)**、`dev check --all --strict` **1465.3 → 1402.7ms (min 1401.3ms / 23.32× vs pre-R8 32.7s)**、`aw compile` **804.2 → 791.1ms (首次破 800ms, min 786.4ms / 6.70×)**；`dev check core --strict`、`verify_repo_meta` 與 21/21 測試 PASS）。

### R45 (`2026-12-24T01:52Z`) — `[PERF]` Agents-Workflow 純字元切片編輯、增量 UTF-8 偏移與單引數巨集快解析

- **瓶頸根因**：`profile_aw_validate.py` 暴露 `agents-workflow` 編譯與驗證層三大熱點：(1) `_run_stage_batch` 對非 ASCII 中文 SKILL.md 檔逐巨集呼叫 `len(text[:s_c].encode("utf-8"))` 與 `ByteEdit` 雙向 UTF-8 編解碼（**28,315 次 `str.encode` = 36ms**），且對無 `<!--` 之文件仍重跑 `extract_html_comment_byte_spans`；(2) `_parse_arg_list` 對最常見之無引數 `()` 與單純字串 `("...")` 仍執行 `_IDENT_RE.match` 與容器配置（**33ms**）；(3) `parse_macro_invocations` 每次呼叫皆無條件 `sorted(specs.keys())`，且 `_classify_enclosing_region` 每次配置 `set` 物件。
- **實作摘要**：
  - `agents-workflow/agents_workflow/compiler.py`：新增純字串 `_apply_char_edits` 直接以字元切片組裝替換結果免去 `ByteEdit` 雙向 UTF-8 轉換；`_run_stage_batch` 改增量維護 `(last_c, last_b)` 位元組偏移（無 `regs` 時零編碼）並僅在 `regs and "<!--" in text` 時計算 HTML 註解區間；`_classify_enclosing_region` 改零配置優先序整數比對。
  - `agents-workflow/agents_workflow/macro_parser.py`：`_parse_arg_list` 新增 `()` 與無跳脫單字串 `("...")` 快路徑並於開頭為 `"` 時跳過 `_IDENT_RE.match`；`parse_macro_invocations` 改 `text.find("@{", pos)` 前置搜尋與延遲 `sorted(specs.keys())`。
- **決策**：`KEEP`（`profile_aw_validate.py` **926.13 → 864.40ms (-6.7%)**、`_run_stage_batch` **469 → 315ms (-32.8%)**、`str.encode` **36 → 8ms (-78%)**、`_parse_arg_list` **33 → 18ms (1.83×)**、`dev check --all --strict` **1402.7 → 1384.3ms (min 1359.0ms / 23.63× vs pre-R8 32.7s)**；`dev check --strict`、35/35 測試與雙倉 `aw release`（0 變更）全 PASS）。

### R46 (`2026-12-24T01:56Z`) — `[PERF]` Core `_walk_nonsymlink_path` POSIX 單趟 `realpath` 快路徑

- **瓶頸根因**：`profile_aw_validate.py` 暴露 `core/filesystem/fs/atomic.py:_walk_nonsymlink_path`（由 `has_symlink_raw_path`、`is_contained_nonsymlink_path`、`resolve_contained_child_dir` 與 VFS／啟動熱路徑廣泛呼叫）僅 500 次呼叫即耗時 **63ms**，主因對每個 POSIX 乾淨絕對路徑皆建 `Path()`、逐段 `os.path.join` + `os.lstat`（10 次），最後又呼叫 `safe_realpath(walk_path)` 再跑第二次 10 層 `lstat`（單次共 22 次 `lstat`）。
- **實作摘要**：
  - `core/filesystem/fs/atomic.py`：`_walk_nonsymlink_path` 於 POSIX 對無 `//`/`/./`/`/../`/尾斜線之乾淨絕對路徑新增快路徑：已存在且非連結目標直接驗證 `os.path.realpath(walk_path) == walk_path` + 逐段 `is_valid_relative_segment`（數學上排除一切祖先連結）；未存在葉檔則驗證現存父目錄非連結且 `realpath(parent) == parent` + 逐段校驗（異常或含相對段一律退回原完整逐層走訪）。
- **決策**：`KEEP`（`_walk_nonsymlink_path` 自 Top 35 消失、`posix.lstat` 減 3,264 次、`profile_aw_validate.py` **864.40 → 834.59ms**、`dev check --all --strict` **1384.3 → 1373.2ms (min 1313.9ms / 24.9×)**、`aw compile` **791.1 → 781.7ms (min 765.6ms / 6.78×)**、`daemon_status` **1155.4 → 1126.2ms**、`ast_status` **749.6 → 729.2ms**、`kdb_status` **775.4 → 757.5ms**；`dev check core --strict`、`verify_repo_meta`、21/21 沙盒測試與 7/7 tmpfs 含 symlink 測試全 PASS）。

### R47 (`2026-12-24T02:03Z`) — `[PERF]` Core `require_typed_tuple`/`frozenset` 零 ABC 快路徑與 `CreateKernel` 任務索引單次複用

- **瓶頸根因**：`cProfile(WorkspaceKernelFactory.create)`（3 輪 726.6ms）暴露兩大啟動開銷：(1) `require_typed_tuple` 與 `require_typed_frozenset` 對純 `tuple`/`list`/`frozenset` 反覆呼叫 `isinstance(..., Sequence/Iterable)` 觸發 24,489 次 `typing.__instancecheck__`／`_abc_subclasscheck`（**37ms**）且對 ASCII 字串重跑 `encode("utf-8")`；(2) `CreateKernel` 在 `Kernel/TasksIndex`（`ensure_installed_tasks_indices_impl`）剛讀檔解析全 5 份 `tasks.index.json` 後即丟棄，10ms 後於 `Kernel/Dispatcher`（`ModuleProviderAdapter._build_descriptors`）再重讀重解析全部 5 份 `tasks.index.json`（`from_json_dict` 合計 885 次 = **92ms**）。
- **實作摘要**：
  - `core/foundation/primitives.py`：`require_typed_tuple` 與 `require_typed_frozenset` 新增 `tuple`/`list`/`frozenset`/`set` 精確型別快路徑、空容器短路、`str`/`int`/`float`/`bool` 免生成器迴圈與 `isascii()` 免編碼（零額外拷貝回傳原 `tuple`/`frozenset`）。
  - `core/surface/cli/index.py`：`IndexedTaskEntry.from_json_dict` 以 `type(x) is list`/`type(x) is dict` 優先取代 `typing.Mapping` ABC 檢查。
  - `core/surface/bootstrap/{provider_adapter,contract_compiler,factory}.py`：新增 `load_valid_disk_tasks_index` 與內部子類 `_BootModuleProviderAdapter`（透過 `create_boot_module_provider` 建構，維持 `ModuleProviderAdapter` 100% 活規格簽名對齊），使 `CreateKernel` 首次 `_build_descriptors` 直接複用 `TasksIndex` 剛驗妥之 `ModuleTasksIndex` 並隨即清空（`invalidate_cache`/`reload` 亦清零）。
- **決策**：`KEEP`（`CreateKernel` **129.68 → 112.19ms (-13.5%)**、`Kernel/Dispatcher` **49.42 → 35.23ms (-28.7%)**、`Kernel/ConfigAndVfs` **38.05 → 30.94ms (-18.7%)**、`Kernel/TasksIndex` **10.57 → 7.40ms (-30.0%)**、`3x CreateKernel+close = 252.5ms (84.2ms/kernel)`；`dev check core --strict`、`verify_repo_meta` 與 10/10 架構及啟動器測試 PASS）。

### R48 (`2026-12-24T02:21Z`) — `[PERF]` Core `ContributesAggregator` 目標 Stat 簽名去重與 `ctb_deref_schema_info` 無 `$ref` 快路徑

- **瓶頸根因**：`ContributesAggregator._compute_target_stat_sig` 在聚合 `core` 擴充點（掃描所有已安裝模組之 `.json` 檔）時，於 POSIX 對每個 `DirEntry` 在 `ent.is_symlink()` 後仍重複呼叫 `is_symlink_or_reparse(ent.path)`（單次呼叫約 1,500 次多餘 `lstat`），並對所有非 `.json` 檔先行排序與執行 `os.path.relpath`；另 `ctb_deref_schema_info` 對 ~90% 不含 `$ref` 的 Schema 節點仍配置 `seen_refs`/`outer_extras` 並動態排序鍵集合。
- **實作摘要**：
  - `core/metadata/contributes/aggregator.py`：`_compute_target_stat_sig` 於 POSIX 免 `ent.is_symlink()` 後二次 `is_symlink_or_reparse`，改以 `ent.path[mod_base_prefix_len:]` 切片與 `ent_name[-5:].lower() == ".json"` 快篩，並延後僅針對 `.json` 項目排序。
  - `core/metadata/contributes/validator.py`：預計算 `_CTB_NON_DESC_EXTRA_KEYS`，`ctb_deref_schema_info` 對不含 `"$ref"` 之 Schema 直出結果免配置中間集合作業。
- **決策**：`KEEP`（同機 A/B 實測 `warm_core_20` **60.04 → 29.43ms (2.04× / -51.0%)**、`cold_core_5` **79.83 → 61.91ms (-22.4%)**、`cold_aw_5` **362.81 → 315.07ms (-13.2%)**、`warm_aw_20` **9.32 → 8.65ms**；`dev check core --strict`、`verify_repo_meta`、9/9 架構測試與 4/4 tmpfs `test_metadata_packaging` 測試全 PASS）。

---

## §3. 停機原因與收官宣告 (Termination Declaration)

- **狀態**：`COMPLETED`
- **停機原因**：開發者於完成 Round 48 後顯式指示「跑完這輪 R48 結束後進入收尾」，提早觸發 Phase 4 終檢與收官（實際執行時長約 **6h 45m**，未達 8h 硬上限 `03:50:45Z`，連續非 `KEEP` 計數 `0/5`）。
- **累計戰果**：階段 1（`P1`）＋ 48 輪實驗（**47 輪 `KEEP`** + **1 輪 `REVERT` (R22)**），於獨立分支 `feat/v2-hardening-and-perf` 落地 **48 筆** 原子開發 commit（收尾交付另記 1 筆 closeout commit）。
- **Step 0 → Final 收官總覽**：詳見 [`perf_summary.md`](./perf_summary.md)（`dev check --all --strict` 32,714→1,522.5ms / **21.5×**、`aw compile` 5,299→872.1ms / **6.08×**、`kdb_docs_check_dirty1_md` 13,695→1,309.4ms / **10.46×**、`kdb_docs_check_clean` 8,593→1,093.6ms / **7.86×**、`kdb_search_dirty1_cs` 7,640→1,100.1ms / **6.94×**；全 6 模組靜態、元數據、編譯與回歸測試全綠，`_yscb_ABTest/v2` 與 `_db_baselines/v2` WAL-free 潔淨還原）。
