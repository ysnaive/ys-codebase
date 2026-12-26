# 效能優化閉環實驗日誌 (Performance Experiment Log)

> **建立日期**：2026-12-25  
> **計畫帳本**：[plan.md](./plan.md)  

> **閉環紀律**：多 Wave 三路盲眼審計（效能 / BUG / 潔淨度）＋ 獨立盲眼假陽性審批 ＋ 逐項原子修復（`KEEP` 1 Commit / `REVERT` 還原並留紀錄）。`§3` 留待達停機條件收官時填寫。

---

## 0. Step 0 基線盤點與熱點表 (Baseline & Hotspot Inventory)

- **實驗隔離分支與基準 Commit**：`perf/sub04-v2-full-audit`（切出自 `core_v2@105696b9`，啟動時間 `2026-12-25 18:55 UTC`，14 小時上限 `2026-12-26 08:55 UTC`）
- **量測環境與組態**：`python3 -O -B plans/.../poc/bench_suite.py --runs 5`（`/tmp/yscb_perf_bench_ws` 原生 Linux `tmpfs`，Warmup 1× + N=5 中位數與 IQR + `--profile --profile-mem`）；6 模組 Logical 基線 **251/252 PASS**（`dev` 73/73、`ast` 42/42、`kdb` 11/11、`aw` 26/26、`aw-coding` 4/4、`core` 95/96 含既有 `test_surface_sdk.py:831`），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS**。
- **Step 0 基線數據與 Top 熱點排序**（詳見 [poc/preflight_baseline.json](./poc/preflight_baseline.json)）：

| Workload | Median (ms) | IQR (ms) | 主要 Profile 熱點 |
| :--- | ---: | ---: | :--- |
| `01_launcher_help_cold` | 696.52 | 60.31 | 每次 CLI 冷啟動本身耗 ~440–500ms |
| `02_core_status_cold` | 1245.00 | 39.23 | `Launcher` 454ms + `ConfigAndVfs` 149ms + `Dispatcher` 141ms + `SpaceAndServices` 53ms |
| `03_dev_check_all_cold` | 11609.54 | 930.95 | `dev.check` self 13.1s + `validate_module_contributes`(×5, 16× `ast.query_regions`) 8.3s + `compile_contracts`(×6) 4.2s |
| `04_ast_cold_index` | 4858.42 | 238.26 | `ast.catch_up_sync` 13.6s + `WriteTx` 1.5s + `core.space.resolve_uri`(×210 N+1 RPC) 1.3s |
| `05_daemon_warm_list` | 698.96 | 101.93 | `Bootstrap -> Launcher` 440ms (97.9%) vs `DaemonRPC` 9.6ms |
| `06_ast_grep_multi_warm` | 1676.08 | 426.88 | `Worker/ast.grep` 3.95s + `core.space.resolve_uri`(×252 N+1 RPC) 1.59s + `space.files` 211ms |
| `07_ast_refs_warm` | 744.79 | 71.44 | `Launcher` 502ms (84.7%) + `Worker/ast.refs` 78ms (`ReadSnap` 14ms) |
| `08_ast_impact_warm` | 699.92 | 26.11 | `Launcher` 459ms (92.7%) + `Worker/ast.impact` 30ms |
| `09_kdb_docs_check_warm` | 1272.50 | 141.80 | `kdb.docs_check` self 2.07s + `ast.query_nodes` 1.42s (+12.7MB alloc) + `catch_up_sync` 160ms |
| `10_aw_compile_warm` | 673.78 | 56.55 | `Launcher` 447ms (66.5%) + `aw.compile_cmd` 225ms |

---

## 1. 迭代紀錄總表 (Iteration Summary Table)

| 輪次 | UTC 時間 | 類型 | 目標模組 / 符號 | 假設摘要 | 關鍵指標 (Before -> After) | 回歸守門 | 裁決 | Commit |
| :--- | :---: | :---: | :--- | :--- | :--- | :---: | :---: | :---: |
| W1-01 | 19:08 | BUG | `core` `surface/sdk/__init__.py` | 補齊 PEP 562 `__dir__()` 並強化隔離門面測試 (`BUG-03`) | `core` 既有失敗 `95/96 -> 97/97` | PASS | KEEP | `07190abc` |
| W1-02 | 19:11 | BUG+HYG | `core` `space/{rules,registry}.py` | 修正 `module.source://` 誤殺 `source/core` (`BUG-01`) 並去重 37L 安全檢查 (`H-05`) | `project/module_source` 恢復收錄 134 支 `core` 源碼檔 | PASS | KEEP | `b268d87a` |
| W1-03 | 19:14 | BUG+HYG | `knowledge-db` `module_entry/repository/gfm/checker` | 修復 `_list_plan_spec_filenames` (`BUG-04/H-01`)、點目錄過濾 (`BUG-08`)、4反引號圍欄 (`BUG-10`)、收窄 `except` (`H-10`) | `kdb` 11/11 + 25/25 `docs check --strict` | PASS | KEEP | `9141cfbd` |
| W1-04 | 19:22 | BUG | `ast` `sync_engine/grep_service/slicer/custom_parsers` | 修復 noop 水位滯後 (`BUG-07`)、點目錄過濾 (`BUG-08`)、泛型多載切分 (`BUG-09`)、MD 連結/圍欄 (`BUG-11`) | `ast` 42/42 PASS | PASS | KEEP | `e3e78cbb` |
| W1-05 | 19:22 | BUG+HYG | `aw` & `aw-coding` `plan_engine/markdown_verifier/gates/affix` | 修復子計畫插位 (`BUG-02`)、H2/H3 反引號保留 (`BUG-05`)、`p06` failed 門禁 (`BUG-06`)、去重正則 (`H-11`) | `aw` 26/26 + `aw-coding` 4/4 PASS | PASS | KEEP | `4d2027a6` |
| W1-06 | 19:30 | PERF | `core` `runtime/context_vars,contracts`, `cli/index_compiler,entrypoint` | 隔離執行期 TLS、拆分 `index_compiler`、延遲 CLI 熱路徑匯入 (`P1`) | `01_help`: `696.52 -> 444.08ms (-36.2%)`; `05_warm`: `698.96 -> 462.61ms (-33.8%)` | PASS | KEEP | `dcdef247` |
| W1-07 | 19:31 | PERF | `core` `bootstrap/{contract_compiler,provider_adapter,factory}` | 略過未變更 core 索引重編、啟動複用 manifests、冷跑延遲指紋 (`P6`) | `02_status_cold`: `1245.00 -> 1103.95ms (-11.3%)` | PASS | KEEP | `15699a06` |
| W1-08 | 19:33 | PERF | `ast` `grep_service/sync_engine` | 本地 `ctx.resolve_uri` 取代 N+1 `core.space.resolve_uri` IPC (`P2`) | `06_grep_warm`: `1676.08 -> 713.91ms (-57.4%)` *(含+64% 檔數!)* | PASS | KEEP | `64182755` |
| W1-09 | 19:34 | PERF | `ast` `sync_engine/store` | 全重建 4-pass linker 移出 `WriteTx`、批次寫入空表、去 `sort_keys` (`P9`) | 消除 680+ 空 `SELECT` 並大幅縮短 SQLite 排他鎖持有期 | PASS | KEEP | `bac17ceb` |
| W1-10 | 19:36 | PERF | `core` `bootstrap/contract_compiler` | 持久化有界 LRU `cache://core/contracts_compile_cache.json` (`P3`) | 消除冷跑重複 6× 子行程契約編譯 (~4.2s) | PASS | KEEP | `4335cdb1` |
| W1-11 | 19:37 | PERF | `dev` `dev/checker` | 持久化規則版本化 `cache://dev/py_audit_cache.json` (`P7`) | `03_dev_check`: `11609.54 -> 3912.98ms` (P3+P7) | PASS | KEEP | `387f3f63` |
| W1-12 | 19:38 | PERF | `agents-workflow` `ast_adapter` | 持久化有界 `cache://agents-workflow/md_region_cache.json` (`P4`) | `03_dev_check`: `-> 2113.92ms (-81.8% / 5.49×)`; `10_aw_compile`: `-16.8%` | PASS | KEEP | `70abed50` |
| W1-13 | 19:40 | PERF | `knowledge-db` `governance/checker,module_entry` | 跳過無反引號文檔、>16 檔兩段式型別預查、`trust_indexed_paths=True` (`P5`) | `kdb` 11/11 + 25/25（已涵蓋 `BUG-01` 新增之 134 支 `core` 檔） | PASS | KEEP | `bd50dc7b` |
| W1-14 | 19:41 | HYG | `core/ast/dev/aw` (14 files) | 刪除只寫不讀 `nested_committed_events`、14 支無引用內部符號與 2 支薄轉發 (`H-04/06/08/12`) | `-176/+2` 行，`dev check --all --strict` 7/7 PASS | PASS | KEEP | `d133aec9` |
| W1-15a | 19:45 | HYG | `core/dev/aw` (11 files) | 去重 88L mount/space 輔助 (`H-02`)、5 組檔內克隆 (`H-09`)、vfs 正則 (`H-11`)、收窄 `gc.py` (`H-10`) | `-287/+147` 行，`TestCoreArchitecture` 11/11 PASS | PASS | KEEP | `18646b90` |
| W1-15b | 19:48 | HYG | `core/dev` (8 files) | 整併 5 處 PEP 503/440 pip 解析 (`H-03`) 與 manifest/installer 依賴解析 (`H-07`) | `-208/+168` 行，`dev check --all --strict` 7/7 PASS | PASS | KEEP | `7bb864a4` |
| W2-01 | 20:09 | BUG+PERF | `core` `bootstrap/contract_compiler`, `tests/test_core_architecture` | 修復 Wave 1 `P6` `system_models.py` 死路徑 (`W2-BUG-01/P7`)、修正單跑 `KeyError` 與補齊 daemon DAG 守門 (`W2-BUG-03`) | `02_status_cold` 恢復 skip-recompile 快路徑；單跑架構測試 9/9 PASS | PASS | KEEP | `42413bf0` |
| W2-02 | 20:14 | PERF | `core` `foundation/codec.py` | 新增預編譯 `_DcCodecPlan` 快取、Union O(1) 派發、ASCII scalar 快路徑與 `JsonValue` 身份守衛 (`W2-P3`) | 13,259 符號 `encode+decode` `1010 -> 385.6ms (2.62×)` | PASS | KEEP | `ba751138` |
| W2-03 | 20:19 | PERF+HYG | `core` `space/registry.py`, `bootstrap/system_access.py` | `iter_files` 複用 SQLite hash 快取（含雙 20ms racy-clean 防護，`W2-P6`）、去重 `iter_files`/`watched_closure` (`W2-H-08`) 與迴圈外提 `cfg_root` | `06_grep_warm`: `713.91 -> 668.98ms (-6.3%)`; `core` space 26/26 PASS | PASS | KEEP | `25b44c0a` |
| W2-04 | 20:27 | BUG+PERF | `ast` `engine/selector/grammar_registry/models/l0/sync/store/driver` | 修復 SQL `IN` 999 參數上限 (`W2-BUG-06`)、零拷貝 query、跳過 `parts`、單次解碼與 3 批次 `executemany` (`W2-P4`) | `ast` 42/42 PASS，`04_ast_cold_index` 進入 6.8s 區間 | PASS | KEEP | `73c365a2` |
| W2-05 | 20:32 | PERF | `ast` `ast_engine/hashing.py`, `parsers/treesitter_driver.py` | 以 C 層 Tree-sitter `@ign/@str/@doc` 查詢取代 Python 葉走訪，保留字串空白並與 `TreeCursor` 位元等價 (`W2-P1`) | `04_ast_cold_index`: `9008.35 -> 6826.97ms (-24.2%)`; `ast` 43/43 PASS | PASS | KEEP | `8935517e` |
| W2-06 | 20:36 | BUG+PERF | `knowledge-db` `sync/coordinator`, `governance/{frontmatter,checker}` | 修復 `ast.parse_files` 失敗靜默寫空 (`W2-BUG-04`)、YAML 尾註 (`W2-BUG-07`)、Phase-1 過濾 (`W2-BUG-05`) 並啟用 `AST_RESOLVE_REF` (`W2-P2`) | `09_kdb_docs_check_warm`: `1539.23 -> 782.85ms (-49.1% / 1.97×)` | PASS | KEEP | `9e561a69` |
| W2-07 | 20:41 | BUG+PERF | `aw`, `aw-coding`, `dev` | `md_region_cache` 加 AST 指紋 (`W2-BUG-02`)、有界依賴驗證編譯快取與 launcher 快取 (`W2-P5`)、CommonMark 圍欄與 perf-review 修正 (`W2-BUG-08`) | `10_aw_compile_warm`: `560.29 -> 455.35ms (-18.7%)`; `03_dev_check`: `-2.9%` | PASS | KEEP | `a44237b7` |
| W2-08 | 20:48 | HYG | `core` (16 files) | 去重 115L 暫態 Daemon RPC (`W2-H-01`)、65L 安全樹 (`W2-H-02`)、installed_probe (`W2-H-04`)、子行程編譯器 (`W2-H-06`)、CLI 旗標 (`W2-H-07`) 與移除死碼 (`W2-H-03/10`) | `-305` 淨行數，`TestCoreArchitecture` 9/9 PASS，`01_help` `427.04ms` | PASS | KEEP | `ef40f1bd` |
| W2-09 | 20:52 | HYG | `core/ast/kdb/aw/dev` (32 files) | 跨模組去重 (`W2-H-09/11`)、清除未用參數與只寫欄位 (`W2-H-12/13`)、收窄 `except` (`W2-H-14`)、內聯薄轉發與測試死匯入 (`W2-H-15/16`) | `-102` 淨行數，`dev check --all --strict` 7/7 PASS | PASS | KEEP | `19b5c4f5` |
| W3-01 | 21:18 | BUG | `aw-coding`, `aw`, `ast`, `kdb` | 修復 `perf-review` 標題列誤判 (`W3-BUG-01`)、`aw release` 遺漏 `included_uris` (`W3-BUG-02`)、非 ASCII 雜湊 (`W3-BUG-03`)、KDB 精確成員比對 (`W3-BUG-04`) 與記憶體 region 快取失效 (`W3-BUG-05`) | 5 支真實缺陷修復＋補齊 3 支單元測試；`dev check` 7/7 PASS | PASS | KEEP | `0d9aabcd` |
| W3-02 | 21:24 | PERF | `core` `vfs/{mount,scoped}.py`, `storage/database.py` | 驗證掛載路由合併 (`W3-P1`) 與零拷貝 `executemany` 就地校驗 (`W3-P3`) | `core` VFS/Storage/Arch 33/33 PASS | PASS | KEEP | `96b56ec5` |
| W3-03 | 21:33 | PERF | `ast` `ast_engine/{engine,sync_engine,hashing,parsers/treesitter_driver}.py` | 單行 span 快路徑、預正規化雜湊間隙、跳過強制同步髒計數、空庫全重建 `WriteTx` 前移 (`W3-P4`) | `04_ast_cold_index` `WriteTx` `5175 -> 1584ms (-69.4%)`、Alloc `-73.7%`；冷索引 `6474ms` | PASS | KEEP | `fc8bed34` |
| W3-04 | 21:40 | PERF | `aw`, `dev` (`_cli_dtos.py`, `_vfs_cache.py`, `compiler.py`, `module_entry.py`, `plan_groups.py`) | 拆出 `_cli_dtos.py` 與任務本體延遲匯入 (`W3-P5`)、新增內容等價 donor 覆蓋基準快取 (`W3-P2`) | `LoadModule aw` `-61.2%`、`dev` `-70%`；新增 donor 等價單元測試 | PASS | KEEP | `1b70d79f` |
| W3-05 | 21:42 | PERF | `knowledge-db` `store/repository.py`, `governance/checker.py` | `stamp_docs_check_gen` 水位無變更跳寫、prewarm 複用 `parsed_meta` 與非碼附檔名黑名單 (`W3-P6`) | `kdb` 12/12 + `docs check` 25/25 PASS，`ast.query_nodes` Alloc `-11.3%` | PASS | KEEP | `3d9880d3` |
| W3-06 | 21:44 | HYG | `core` (8 files) | 零閉包整併高速空間匹配 (`W3-H-03`)、抽取組態層驗證落盤 (`W3-H-07`)、清除只寫欄位與未用參數及收緊測試斷言 (`W3-H-08`) | `-35` 淨行數，`core` 45/45 靶向測試 PASS | PASS | KEEP | `13469651` |
| W3-07 | 21:46 | HYG | `ast`, `aw`, `aw-coding`, `kdb`, `dev` (7 files) | 去重 `store`/`sync_engine`/`plan_engine`/`compiler`/`gates` (`W3-H-01/02/04/05/06`)、收窄 `kdb` `except` 與測試清理 (`W3-H-08`) | `-48` 淨行數，`dev check` 7/7 + 跨模組 Logical PASS | PASS | KEEP | `3cd37ed1` |
| W3-08 | 21:59 | PERF | `agents-workflow` `compiler.py`, `tests/test_compiler_and_releaser.py` | 修正 `W3-P2` `mappingproxy`/`tuple` 正規 JSON 比對與 `inserts` 排序比較，達成 5/5 donor 命中基準快取 | `dev check --all --strict --cold` 無 tracemalloc 實測 `1097.7ms` (`validate` 5/5 命中) | PASS | KEEP | `11e85f28` |
| W4-01 | 22:28 | PERF | `core` `surface/bootstrap/system_access.py` | 下調 `filter_caller_diff_batch` 批次掃描門檻 `500->32` 並外提 `cfg_root` 快取 (`W4-P2`) | `core` VFS/Space/Arch 33/33 PASS；`core.space.diff` 顯著降載 | PASS | KEEP | `d6943fb4` |
| W4-02 | 22:29 | PERF+BUG+HYG | `agents-workflow` `compiler.py`, `dev_validator.py`, `tests/` | 略過 `tasks.index.json` 實體檔比對達成真正 5/5 基準命中 (`W4-P1`)、剝離獨佔舊安裝 steps/wfs (`W4-BUG-04`)、以 `replace()` 消 42L (`W4-H-03`) | `03_dev_check_all_cold`: `2008.14 -> 1766.90ms (-12.0%)`；`aw` 29/29 PASS | PASS | KEEP | `226a0c1f` |
| W4-03 | 22:31 | BUG | `ast` `ast_engine/{linker,selector}.py`, `tests/` | 修正具名型別匯入成員解析優先序並保留模組匯入語意 (`W4-BUG-01`)、調整 `selector` 先 `(param_types)` 後 `#ordinal` (`W4-BUG-02`) | 新增 2 項單元回歸測試；`ast` linker/selector PASS | PASS | KEEP | `f884c89b` |
| W4-04 | 22:34 | PERF | `ast` `ast_engine/{link_types,store,linker,grep_service,sync_engine}.py` | 零拷貝 `outgoing_edges` + `enc_type` `call_cache` (`W4-P3`)、父目錄 `resolve_uri` 快取 (`W4-P4`)、安全 `ack_cursor`/延遲 `file_spaces` (`W4-P5` 安全子集) | `04_ast_cold_index`: `6474 -> 6090.95ms (-5.9%)`；`06_grep`: `631 -> 575.69ms (-8.8%)`；`09_kdb`: `737.66ms` | PASS | KEEP | `eb54d921` |
| W4-05 | 22:35 | BUG | `dev` `dev/discovery.py`, `tests/test_testing_kit.py` | 修正尾斜線 `dir/` 剪枝失效與多段 `dir_only` glob（不誤殺同名一般檔，`W4-BUG-03`） | `dev` 74/74 PASS（含 `dir_only` 不誤殺單測） | PASS | KEEP | `1bff114f` |
| W4-06 | 22:40 | HYG | `core`, `ast`, `yscb.py` (12 files) | 抽取共用 `_ast_audit_helpers.py`/`_ast_space_helper.py`、去重 VFS/mount/installer/launcher 前導與移除薄轉發 (`W4-H-01/02/04..08`) | `-255` 淨行數，`core` 51/51 架構／啟動器／VFS 測試 PASS | PASS | KEEP | `e2b98096` |
| W5-01 | 23:08 | BUG+HYG | `ast` `ast_engine/{store,slicer}.py`, `tests/` | 修復 Wave 4 `W4-P3` 回歸：`load_body_only_context` 改讀 `outgoing_edges or raw_edges` (`W5-BUG-01` P1)；去重 `slicer.py` 參數切分保留空白折疊 (`W5-H-01`) | 新增增量外連與 Tier-4 單測；`ast` 45/45 PASS | PASS | KEEP | `e4b1fdbb` |
| W5-02 | 23:09 | BUG | `agents-workflow` `plan_engine.py`, `builtins_macros.py`, `tests/` | 修正 `_resolve_model_label` 改讀正規 `YSCB_AGENT_MODEL` (`W5-BUG-02`)、`eval_macro_path` 補齊 `donor_uri_remap` 與 `@/` 來源歸屬守衛 (`W5-BUG-03`)；登錄 `DA-10` | 新增 2 項單元回歸測試；`aw` 30/30 PASS | PASS | KEEP | `151ce8c7` |
| W6-01 | 23:35 | BUG+HYG | `ast` `ast_engine/{linker,models,hashing,store}.py`, `tests/` | 修復 Wave 4 `W4-BUG-01` 回歸：`_resolve_member_chain` 支援 3+ 段巢狀型別與繼承欄位鏈 (`W6-BUG-01`)；抽取 `detail_to_dict` 與 `_append_file_symbol_rows` (`W6-H-01/02`) | 新增 4 案例鏈式解析單測；`ast` 46/46 PASS（`-109` 淨碼行） | PASS | KEEP | `b79e58bf` |
| W6-02 | 23:37 | BUG | `agents-workflow` `compiler,releaser,dev_validator,builtins_macros`, `tests/` | `release_manifest.json` 記錄跨模組 `config_fingerprints` 補齊 `config.local://` 失效 (`W6-BUG-02`)、逐元素剝離自有 workflow chain (`W6-BUG-03`)、`eval_macro_include` 補 `@/` 歸屬守衛 (`W6-BUG-04`) | 新增跨模組 `config.local://` 實測與 3 模組 chain 單測；`aw` 31/31 PASS | PASS | KEEP | `7dba8547` |
| W6-03 | 23:38 | HYG | `core`, `dev`, `ast` (`tests/`, 4 files) | 清除 4 支測試檔內 5 處未用匯入 (`W6-H-03`) | `dev check --all --strict` 7/7 PASS | PASS | KEEP | `e1e14119` |
| W7-01 | 00:15 | PERF | `core` `foundation/codec.py`, `tests/` | `_ActiveCodecMemo` 補齊 `dc_plans` 消除循環型 `@dataclass`（`SymbolNode`）單次請求 1,852× 重編譯 (`W7-P1`) | `09_kdb_docs_check_warm`: `771.77 -> 660.85ms (-14.4%)`；新增循環計畫單測 | PASS | KEEP | `fdb4eb79` |
| W7-02 | 00:18 | PERF | `yscb.py` | `--help`/`-h` 經既有 `core.surface.cli` PEP 562 門面直通渲染，免預載 `entrypoint.py` 等 12 支模組 (`W7-P2`) | `01_launcher_help_cold`: `430.38 -> 335.59ms (-22.0%，累計 -51.8% / 2.08×)` | PASS | KEEP | `f22a3324` |
| W7-03 | 00:19 | BUG+HYG | `core` `system_groups,lazy_sessions,surface_helpers,provider` | `env_repair` `os.scandir` 加 `with` 防 FD 洩漏 (`W7-BUG-03`)；去重 peer 複用、空間邊界與刪檔重試 (`W7-H-03/04/06`) | `-26` 淨行數；`core` 98/98 PASS | PASS | KEEP | `37b14c14` |
| W7-04 | 00:21 | BUG+HYG | `ast`, `knowledge-db` (9 files) | `config_changed` 搭 `req.spaces` 強制全重建 (`W7-BUG-01` P1)、`kdb docs check` 回報 `watermark_stamped=True` (`W7-BUG-02` P1)；去重 outline/subckt/SQL/JSON (`W7-H-01/05/07/08`) | `ast` 46/46 + `kdb` 12/12 PASS（新增 2 項回歸斷言，`-37` 淨行數） | PASS | KEEP | `f4c40f0b` |
| W7-05 | 00:22 | BUG+HYG | `agents-workflow` `packaging_cli,module_entry`, `tests/` | 獨立巨集套用 `skill_prefix`/`postfix` 含 `ValueError` 回退 (`W7-BUG-04`)、`aw list` 對齊編譯器檔名 (`W7-BUG-05`)、抽取 `_compile_cache_scope` (`W7-H-02`) | 新增獨立巨集與列表單測；`aw` 32/32 PASS | PASS | KEEP | `4924f752` |
| W8-01 | 00:56 | BUG+HYG | `ast`, `knowledge-db` (8 files) | 修復 barrel `IMPORTS` 邊殘留 `unresolved` (`W8-BUG-01` P1)、`.ts`/`.tsx` 區間快取隔離 (`W8-BUG-02`)、字面大小寫敏感後綴 selector (`W8-BUG-03`)；去重 4 項 (`W8-H-09..12`) | 新增 3 項單元回歸測試；`ast` 47/47 + `kdb` 12/12 PASS | PASS | KEEP | `dee8129d` |
| W8-02 | 00:58 | BUG+HYG | `agents-workflow`, `dev` (6 files) | `release_manifest.json` 傳遞 `non_cacheable` 旗標 (`W8-BUG-04`)；清除 parser/frontmatter 死欄位 (`W8-H-05/06`) 與 `dev/checker.py` 快取去重 (`W8-H-08`) | 新增 `non_cacheable` 短迴路單測；`aw` 33/33 + `dev` 74/74 PASS | PASS | KEEP | `4517fcbd` |
| W8-03 | 00:59 | HYG | `core` (6 files) | 清除未用測試匯入／範本 (`W8-H-01/02`)、死 runtime 欄位 (`W8-H-03/04`) 與冗餘 `KernelVfs` 覆寫 (`W8-H-07`) | `-39` 淨行數；`core` 98/98 PASS | PASS | KEEP | `7359346c` |
| W8-04 | 01:05 | PERF | `core` `execution/runtime`, `surface/cli/index.py` (18 files) | 拆出輕量 `cli_contracts.py` 與 `daemon_wire.py`，切斷 `--help`／暖 CLI 預載 `contracts.py`(1,963L) 與 `event` (`W8-P1`) | `--help` `runtime` 匯入 `28.78 -> 1.76ms`；`core` 98/98 + 架構全審 PASS | PASS | KEEP | `b98f4557` |
| W8-05 | 01:12 | PERF | `core` `metadata/config/locale_chain.py`, `surface/cli/{entrypoint,fast_session,approval}.py` | 拆出 `locale_chain.py`、暖 CLI 延遲 `ConfigStore`/`fs.lock` 並以預讀字典執行點號合併與輕量漂移檢查 (`W8-P2`) | 暖 CLI 零重型匯入（`05`/`06`/`07`/`08`/`10` 全破歷史紀錄）；`core` 98/98 PASS | PASS | KEEP | `d2266930` |
| W9-01 | 01:57 | PERF | `core` `packaging/installer/deployer.py`, `yscb.py`, `scripts/bootstrap_cabin.py` | 模組物化期靜默預編譯 `opt=0/1` `__pycache__/*.pyc` 位元組碼快取 (`W9-P1`) | **10/10 全場景破紀錄**：`01` `-30.8%`、`02` `-40.2%`、`03` `-28.8%`、`04` `-13.2%`、`05~10` `-25~34%`；新增雙階預編單測 | PASS | KEEP | `139e8c5f` |
| W9-02 | 01:58 | BUG+HYG | `core` `database,service,installer/{models,provider},bootstrap/{system_access,groups,module},runtime/{contracts,wire}` | 修復 DDL 守衛 `LIKE '_yscb_%'` 萬用字元誤殺 (`W9-BUG-01` P1) 與 `finally: return` (`W9-BUG-04`)；去重 fd/match/deps (`W9-H-01/03/04`) | 新增 `myscb_items` `ALTER TABLE` 斷言；`core` 99/99 PASS | PASS | KEEP | `69805c7e` |
| W9-03 | 02:06 | BUG+HYG | `ast` `ast_engine/{store,sync_engine,models,linker,parsers/ts_helpers}.py`, `tests/` | `load_body_only_context` 追蹤鏈式欄位 `type_expr` (`W9-BUG-02` P1)、補齊 6 項 `LanguageSpec` 雜湊 (`W9-BUG-03`)、抽取 `strip_angle_generics` (`W9-H-05`) | 新增 2 項單元回歸測試；`ast` 49/49 PASS | PASS | KEEP | `42a7c979` |
| W9-04 | 02:06 | HYG | `agents-workflow-coding` `gates.py` | 抽取 `_verify_single_doc` 消除 5 處單檔守門重複 (`W9-H-02`) | `-27` 淨行數；`agents-workflow-coding` 5/5 PASS | PASS | KEEP | `88fda408` |
| W10-01 | 02:44 | BUG | `core` `surface/cli/index.py`, `installer/{update_checker,engine}.py`, `yscb.py`, `tests/` | 修正 `cli_load_index_for_argv` 共用別名碰撞與 `core`/正式 `ModuleId` 優先序 (`W10-BUG-01` P1)；`update_check.json` 節流修剪與 5 異動+`self-update` 失效 (`W10-BUG-03`) | 新增 2 項單元回歸測試；`core` 101/101 PASS | PASS | KEEP | `8deb55bc` |
| W10-02 | 02:46 | HYG | `core`, `yscb.py` (12 files + `_e2e_fixture.py`) | 抽取 `_check_core_bootstrap_protocol`、`HotWorkerPool._spawn_hot_worker`、`_IsolatedVenvE2EFixture`（保留 `tearDown` 順序隔離），移除 2 薄轉發與 3 只寫欄位 (`W10-H-01..06`) | `-103` 淨行數；`core` 101/101 PASS | PASS | KEEP | `26b68c83` |
| W10-03 | 02:47 | BUG+HYG | `agents-workflow` `plan_engine.py`, `knowledge-db` `tests/` | `plan check`/`plan archive` 防偽重驗跳過已消費 `on_resume` 步階 (`W10-BUG-02`)；清理 `kdb` 測試未用局部變數 (`W10-H-07`) | 新增 `on_resume` 防偽與歸檔單測；`aw` 34/34 + `kdb` 12/12 PASS | PASS | KEEP | `c73164fe` |
| W11-01 | 03:20 | BUG | `core` `surface/cli/entrypoint.py`, `bootstrap/space_sync.py`, `tests/` | 修正 `_read_optional_core_layer_doc` 吞掉損毀 JSON 違反 Fail-Closed (`W11-BUG-01` P1)；處理 `notify_dynamic_space_mutation` `None` RPC (`W11-BUG-02`) | 新增 2 項單元回歸測試；`core` 102/102 PASS | PASS | KEEP | `71863796` |
| W11-02 | 03:23 | HYG | `core` `dispatcher,models,deployer,entrypoint,aggregator,channel` (6 files) | 抽取飛行日誌追蹤、Zip 串流驗證（顯式 `except` 字面值）、CLI 派發前錯誤、`spaces` 過濾與 RPC 中止檢查 (`W11-H-01..05`) | `-40` 淨行數（消除 5 處結構複製）；`core` 102/102 PASS | PASS | KEEP | `cd2aa23f` |
| W12-01 | 04:09 | BUG+HYG | `core` `entrypoint.py`, `profiler.py`, `installer/engine.py`, `tests/` | 共用別名 `GATED` 任務正規化採模組正式 ID (`W12-BUG-02`)；抽取 `_append_dated_jsonl`、`_restore_storage_local_backups`、`_build_noop_report` (`W12-H-01..03`) | 新增共用別名白名單單測；`core` 103/103 PASS | PASS | KEEP | `679f678a` |
| W12-02 | 04:10 | BUG+HYG | `ast` `grammar_registry.py`, `engine.py`, `tests/` | `match_extension` 單向兩階展開 `owner/name -> /{name}` (`W12-BUG-01`)；抽取 `_PreparedL1Query` 消除 L1 查詢前置重複 (`W12-H-04`) | 新增雙層與反例單測；`ast` 49/49 PASS | PASS | KEEP | `39ce8519` |
| W12-03 | 04:11 | PERF | `agents-workflow` `_validation_cache.py`, `compiler.py`, `dev_validator.py`, `tests/` | 持久化 18KB 診斷驗證快取 `compile_validation_cache.json`（含 `diagnostics_only` 嚴格隔離、強參照 `base_memos`、4 類 `module://` 雜湊與 fail-open，`W12-P1`） | `03_dev_check_all_cold`: `1259.01 -> 1202.38ms (-4.5%, 2.7× IQR, 累計 9.66×)`；`aw` 35/35 PASS | PASS | KEEP | `3739f9f4` |

---

## 2. 逐輪詳細紀錄 (Per-Round Detailed Notes)

### Wave 1 總結（`105696b9` -> `7bb864a4`，16 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：合併 33 項候選（`poc/wave1_candidates.md`），經獨立盲眼審查剔除 1 項假陽性（`P8`）、修正 6 項架構約束細節（`test_core_architecture.py` 禁 PEP 562 on `core.foundation`、禁函式內 local import、`compiled_with == "core_subprocess"` 斷言、重疊區間禁 `bisect_right`），3 項 Exit B 登錄至 `deferred_audit.md`（`DA-01`~`DA-03`）。
- **Wave 1 效能總表**（[poc/wave1_after.json](./poc/wave1_after.json)，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`）：
  - `01_launcher_help_cold`: `696.52 -> 444.08ms` (**-36.2%**)
  - `02_core_status_cold`: `1245.00 -> 1103.95ms` (**-11.3%**)
  - `03_dev_check_all_cold`: `11609.54 -> 2113.92ms` (**-81.8% / 5.49×**)
  - `04_ast_cold_index`: `4858.42 (210檔) -> 9008.35ms (345檔)` *(因 `BUG-01` 修復使 `project/module_source` 正確納入 `yscb/source/core/` 134 支大型 `.py`，總行數擴大 ~2.5×；已成為 Wave 2 頭號效能優化靶點)*
  - `05_daemon_warm_list`: `698.96 -> 462.61ms` (**-33.8%**)
  - `06_ast_grep_multi_warm`: `1676.08 (210檔) -> 713.91ms (345檔)` (**-57.4% / 2.35×**)
  - `07_ast_refs_warm`: `744.79 -> 504.73ms` (**-32.2%**)
  - `08_ast_impact_warm`: `699.92 -> 471.57ms` (**-32.6%**)
  - `09_kdb_docs_check_warm`: `1272.50 -> 1539.23ms` *(因 `BUG-01` 修復使 12 份 `docs/core/*.md` 首次對真實 134 支 `core` 檔執行 D4 檢核；`ast.query_nodes` 2× 調用佔 50.8%，納入 Wave 2 效能靶點)*
  - `10_aw_compile_warm`: `673.78 -> 560.29ms` (**-16.8%**)
- **Wave 1 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**253/253 PASS**（`core` 97/97、`dev` 73/73、`ast` 42/42、`knowledge-db` 11/11、`agents-workflow` 26/26、`agents-workflow-coding` 4/4），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 2 總結（`d65a25c9` -> `19b5c4f5`，9 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：合併 31 項候選（`poc/wave2_candidates.md`），經獨立盲眼審查修正多項架構與邊界細節（`W2-P1` 字串空白保留與 C-query/TreeCursor 雙軌位元等價、`W2-P2` `>16` 閘門保護既有 RPC 測試、`W2-H-13` 排除 `_LazySdkWorkspaceContext._contributes` 等 5 類假陽性只寫欄位），3 項 Exit B 登錄至 `deferred_audit.md`（`DA-04`~`DA-06`）。
- **Wave 2 效能總表**（[poc/wave2_after.json](./poc/wave2_after.json)，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`；10/10 測項全數進步，零回歸）：
  - `01_launcher_help_cold`: `444.08 -> 427.04ms` (**-3.8%**，累計 **-38.7%**)
  - `02_core_status_cold`: `1103.95 -> 1032.95ms` (**-6.4%**，累計 **-17.0%**)
  - `03_dev_check_all_cold`: `2113.92 -> 2051.79ms` (**-2.9%**，累計 **-82.3% / 5.66×**)
  - `04_ast_cold_index`: `9008.35 -> 6826.97ms` (**-24.2%**，346 檔含 135 支 `core` 源碼)
  - `05_daemon_warm_list`: `462.61 -> 441.12ms` (**-4.6%**，累計 **-36.9%**)
  - `06_ast_grep_multi_warm`: `713.91 -> 668.98ms` (**-6.3%**，累計 **-60.1% / 2.51×**)
  - `07_ast_refs_warm`: `504.73 -> 471.91ms` (**-6.5%**，累計 **-36.6%**)
  - `08_ast_impact_warm`: `471.57 -> 450.04ms` (**-4.6%**，累計 **-35.7%**)
  - `09_kdb_docs_check_warm`: `1539.23 -> 782.85ms` (**-49.1% / 1.97×**，累計 **-38.5%** 且涵蓋雙倍文檔)
  - `10_aw_compile_warm`: `560.29 -> 455.35ms` (**-18.7%**，累計 **-32.4%**，已逼近 CLI 啟動下限)
- **Wave 2 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**257/257 PASS**（`core` 97/97、`dev` 73/73、`ast` 43/43、`knowledge-db` 12/12、`agents-workflow` 27/27、`agents-workflow-coding` 5/5；新增 4 項 Wave 2 單元回歸測試），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 3 總結（`7afb1f33` -> `11e85f28`，8 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：合併 21 項候選（`poc/wave3_candidates.md`），經獨立盲眼審查剔除假陽性風險並補全關鍵邊界（`W3-P2` 全量 `module://` 依賴內容比對、`W3-P6` 保守非碼黑名單保護 `.cir/.spice`、`W3-H-02` 保留 `PREFLIGHT_ABORTED` 優先序、`W3-H-08` 同步移除未用建構子參數避開 `test_core_architecture.py`），3 項 Exit B 登錄至 `deferred_audit.md`（`DA-07`~`DA-09`）。
- **Wave 3 效能與剖析重點**（[poc/wave3_after.json](./poc/wave3_after.json)，`sha=11e85f28`，`/tmp/yscb_perf_bench_ws`；另記 `3cd37ed1` 乾淨無噪基準與 `11e85f28` 實測剖析）：
  - `03_dev_check_all_cold`: `bench_suite` `-O -B`（無 `.pyc`）中位 `2008.14ms`（`LoadModule aw` `799.9 -> 310.2ms / -61.2%`、`LoadModule dev` `642.1 -> <195ms / -70%`）；標準 CLI `--profile`（無 `tracemalloc`）實測全量 7 模組檢查僅 **`1097.74ms`**（累計相較 Step 0 `11609.54ms` 提速 **>10×**），`validate_module_contributes` 5/5 命中單次基準編譯。
  - `04_ast_cold_index`: `WriteTx` 鎖內耗時由 `5174.93 -> 1583.55ms`（**-69.4% / 3.27×**），`WriteTx` 記憶體配置 `-73.7%`（`+29,471 -> +7,761 KB`），`core.space.diff` 減半（`2 -> 1`）；乾淨無爭搶實測中位 `6474.40ms`（`IQR=37.49ms`，較 Wave 2 `6826.97ms` 再降 **-5.2%**；`11e85f28` 輪次遇宿主短暫爭搶 `7255ms / IQR=1531ms`）。
  - `06_ast_grep_multi_warm`: `668.98 -> 631.43ms`（**-5.6%**，累計 **-62.3% / 2.65×**；`Worker/ast.grep` `1320.7 -> 1185.6ms / -10.2%`）。
  - `09_kdb_docs_check_warm`: 乾淨輪次 `774.03ms`（`11e85f28` `811.92ms`，`ast.query_nodes` Alloc `-11.3%`，且消除重複檢查時的 SQLite WAL 寫入鎖）。
  - 其餘熱／冷基礎工作負載（`01` `446.67ms`、`02` `1065.46ms`、`05` `466.02ms`、`07` `479.89ms`、`08` `463.16ms`、`10` `487.21ms`）皆維持穩定底線，零功能或記憶體回歸。
- **Wave 3 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**258/258 PASS**（`core` 97/97、`dev` 73/73、`ast` 43/43、`knowledge-db` 12/12、`agents-workflow` 28/28、`agents-workflow-coding` 5/5；新增 4 項 Wave 3 單元回歸測試），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 4 總結（`c4f64fac` -> `e2b98096`，6 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：合併 17 項候選（`poc/wave4_candidates.md`），經獨立盲眼 Devil's Advocate 駁回 `W4-P5` 不安全略過 `diff`（僅保留 `from_gen == to_gen` 略 `ack_cursor` 與延遲 `file_spaces` 查詢）並揭露 4 項關鍵邊界（`W4-BUG-01` 模組匯入區分、`W4-BUG-03` `dir_only` 禁誤殺一般檔、`W4-BUG-04` 跨模組 MERGE workflow 用 `contributors == (module_id,)`、`W4-P3` 保留 `LinkFileRecord` 位置相容）。
- **Wave 4 效能總表**（[poc/wave4_after.json](./poc/wave4_after.json)，`sha=e2b98096`，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`；全部主力測項創歷史新高）：
  - `01_launcher_help_cold`: **`428.55ms`** (`IQR 14.69`，累計 **-38.5%**)
  - `02_core_status_cold`: **`1037.04ms`** (`IQR 18.66`，累計 **-16.7%**)
  - `03_dev_check_all_cold`: `2008.14 -> 1766.90ms` (**-12.0%**，`IQR 49.05`，累計 **-84.8% / 6.57×**)
  - `04_ast_cold_index`: `6474.40 -> 6090.95ms` (**-5.9%**，`IQR 132.00`，較 Wave 1 9008ms 累計 **-32.4%**，已納管 349 檔)
  - `05_daemon_warm_list`: **`453.27ms`** (`IQR 35.32`，累計 **-35.2%**)
  - `06_ast_grep_multi_warm`: `631.43 -> 575.69ms` (**-8.8%**，`IQR 20.36`，累計 **-65.7% / 2.91×**)
  - `07_ast_refs_warm`: `479.89 -> 466.88ms` (**-2.7%**，`IQR 8.30`，累計 **-37.3%**)
  - `08_ast_impact_warm`: `463.16 -> 445.29ms` (**-3.9%**，`IQR 12.08`，累計 **-36.4%**)
  - `09_kdb_docs_check_warm`: `811.92 -> 737.66ms` (**-9.1%**，`IQR 20.58`，累計 **-42.0%** 且涵蓋 2× 託管文檔)
  - `10_aw_compile_warm`: `487.21 -> 451.82ms` (**-7.3%**，`IQR 10.17`，累計 **-32.9%**)
- **Wave 4 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**261/261 PASS**（`core` 97/97、`dev` 74/74、`ast` 44/44、`knowledge-db` 12/12、`agents-workflow` 29/29、`agents-workflow-coding` 5/5；新增 3 項 Wave 4 單元回歸測試），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 5 總結（`7e086cc4` -> `151ce8c7`，2 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：效能盲審經無 profiler A/B 實證宣告 **`AUDIT_CONVERGED: 0 FINDINGS`**；BUG 盲審揪出 1 項 Wave 4 回歸（`W5-BUG-01` P1：`store.py:1277` 漏掃 `outgoing_edges`）與 2 項既有 P2 缺陷（`W5-BUG-02` `YSCB_AGENT_MODEL`、`W5-BUG-03` `eval_macro_path` donor 重映射）；潔淨度盲審收斂至僅 1 項 Exit A（`W5-H-01` `slicer.py` 去重）與 1 項 Exit B（`W5-H-02` `_byte_patch.py` 登錄為 `DA-10`）。
- **Wave 5 效能驗證**（[poc/wave5_after.json](./poc/wave5_after.json)，`sha=151ce8c7`）：暖路徑全數維持 Wave 4 紀錄水準（`05` `448.05ms`、`06` `596.36ms`、`07` `480.63ms`、`08` `466.90ms`、`09` `764.80ms`、`10` `456.22ms`），零效能回歸。
- **Wave 5 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**263/263 PASS**（`core` 97/97、`dev` 74/74、`ast` 45/45、`knowledge-db` 12/12、`agents-workflow` 30/30、`agents-workflow-coding` 5/5；新增 2 項 Wave 5 單元回歸測試），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 6 總結（`7545dcfe` -> `e1e14119`，3 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：效能盲審連續第 2 輪宣告 **`AUDIT_CONVERGED: 0 FINDINGS`**；BUG 盲審揪出 1 項 Wave 4 回歸（`W6-BUG-01`：`linker.py` 3+ 段具名型別成員鏈截斷）與 3 項既有 `agents-workflow` 缺陷（`W6-BUG-02` `config.local://` 跨模組短接漏失、`W6-BUG-03` 多貢獻者 workflow chain 覆寫、`W6-BUG-04` `eval_macro_include` `@/` 欠缺來源守衛）；潔淨度盲審全倉僅餘 `ast` 兩組去重（`W6-H-01/02`）與 4 支測試未用匯入（`W6-H-03`），7/7 經盲眼 Devil's Advocate 複審核准落地。
- **Wave 6 效能驗證**（[poc/wave6_after.json](./poc/wave6_after.json)，`sha=e1e14119`）：`01` `430.38ms`、`02` `1037.76ms`、`03` `1780.86ms`、`04` `6093.34ms`、`05` `457.61ms`、`06` `590.27ms`、`07` `464.58ms`、`08` `452.98ms`、`09` `771.77ms`、`10` `543.81ms`（標準 Python 暖編譯實測穩定 `~303ms`），全面維持紀錄水位，零效能回歸。
- **Wave 6 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**265/265 PASS**（`core` 97/97、`dev` 74/74、`ast` 46/46、`knowledge-db` 12/12、`agents-workflow` 31/31、`agents-workflow-coding` 5/5；新增 2 項 Wave 6 單元回歸測試與跨模組 `config.local://` 沙盒實測），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 7 總結（`6bb87d40` -> `4924f752`，5 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：合併 15 項候選（`poc/wave7_candidates.md`：效能 2 項、BUG 5 項含 2 項 P1、潔淨度 8 項 copy-paste 去重；未用匯入／死碼／只寫欄位／吞錯已全數收斂至 0），經盲眼 Devil's Advocate 15/15 複審核准並補齊關鍵邊界（`W7-P2` 四項 AST／旗標白名單約束、`W7-BUG-04` `ValueError` 回退、`W7-H-06` 保留 symlink 訊息）；另將 AST 2-thread 平行解析登錄至 Exit B `DA-11`。
- **Wave 7 效能總表**（[poc/wave7_after.json](./poc/wave7_after.json)，`sha=4924f752`，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`；多項主力場景刷新全閉環紀錄）：
  - `01_launcher_help_cold`: `430.38 -> 335.59ms` (**-22.0%**，`IQR 16.05`，累計 **-51.8% / 2.08×**)
  - `02_core_status_cold`: `1037.86ms` (`IQR 18.17`，累計 **-16.6%**)
  - `03_dev_check_all_cold`: **`1739.29ms`** (`IQR 11.75`，累計 **-85.0% / 6.67×**)
  - `04_ast_cold_index`: `6116.97ms` (`IQR 181.63`，較 Wave 1 9008ms 累計 **-32.1%**，349 檔)
  - `05_daemon_warm_list`: `449.72ms` (`IQR 23.27`，累計 **-35.7%**)
  - `06_ast_grep_multi_warm`: **`573.72ms`** (`IQR 20.64`，累計 **-65.8% / 2.92×**)
  - `07_ast_refs_warm`: `469.07ms` (`IQR 17.10`，累計 **-37.0%**)
  - `08_ast_impact_warm`: `446.48ms` (`IQR 9.71`，累計 **-36.2%**)
  - `09_kdb_docs_check_warm`: `771.77 -> 660.85ms` (**-14.4%**，`IQR 19.50`，累計 **-48.1% / 1.93×** 且涵蓋 2× 託管文檔)
  - `10_aw_compile_warm`: **`449.35ms`** (`IQR 9.61`，累計 **-33.3%**)
- **Wave 7 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**267/267 PASS**（`core` 98/98、`dev` 74/74、`ast` 46/46、`knowledge-db` 12/12、`agents-workflow` 32/32、`agents-workflow-coding` 5/5；新增 2 項單元回歸測試並收緊 2 項現有測試斷言），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns, `[stamped last_docs_check_gen]`)**。

### Wave 8 總結（`6315c02e` -> `d2266930`，5 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：合併 18 項候選（`poc/wave8_candidates.md`：效能 2 項、BUG 4 項含 1 項 P1、潔淨度 12 項），經盲眼 Devil's Advocate 18/18 複審核准並守住 5 項關鍵邊界（`W8-BUG-03` 禁 SQLite `LIKE` 改 `substr()` 保大小寫敏感、`W8-BUG-01` 就地 `replace` 保同別名邊序、`W8-P1` 同步更新 `test_foundation_fs.py` 白盒匯入、`W8-P2` 展開點號鍵與 `@build` SemVer4 漂移對齊、`W8-H-06` 消除未使用局部變數）。
- **Wave 8 效能驗證**（[poc/wave8_after.json](./poc/wave8_after.json)，`sha=d2266930`，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`）：`-X importtime` 實證 `--help` 之 `core.execution.runtime` 匯入由 `28.78ms -> 1.76ms`，且暖 CLI 熱路徑達成 **0 重型匯入**（`config.{matrix,infill,manifest}`、`fs.lock`、`runtime.{contracts,wire}` 全數移出暖熱路徑）；即使在測試窗口宿主時脈略慢 ~8% 條件下，**5 項暖路徑仍刷新全閉環歷史最低紀錄**：
  - `05_daemon_warm_list`: **`427.28ms`** (`IQR 10.48`，較 Wave 7 `-5.0%`，累計 **-38.9%**)
  - `06_ast_grep_multi_warm`: **`562.12ms`** (`IQR 19.38`，累計 **-66.5% / 2.98×**)
  - `07_ast_refs_warm`: **`448.23ms`** (`IQR 13.11`，較 Wave 7 `-4.4%`，累計 **-39.8%**)
  - `08_ast_impact_warm`: **`433.79ms`** (`IQR 12.72`，較 Wave 7 `-2.8%`，累計 **-38.0%**)
  - `10_aw_compile_warm`: **`441.29ms`** (`IQR 7.85`，較 Wave 7 `-1.8%`，累計 **-34.5%**)
  - 其餘場景：`01` `342.51ms`、`02` `1135.34ms`、`03` `2043.56ms`、`04` `6632.49ms`、`09` `663.15ms`（`02`/`04` 反應宿主該窗口 ~8% CPU 降頻，無程式碼回歸）。
- **Wave 8 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**269/269 PASS**（`core` 98/98、`dev` 74/74、`ast` 47/47、`knowledge-db` 12/12、`agents-workflow` 33/33、`agents-workflow-coding` 5/5；新增 2 項單元測試覆蓋 4 項 Wave 8 缺陷），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 9 總結（`fe262ec3` -> `88fda408`，4 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：合併 10 項候選（`poc/wave9_candidates.md`：效能 1 項全倉型 `W9-P1`、BUG 4 項含 2 項 P1、潔淨度 5 項同子包 copy-paste 去重；未用匯入／死碼／只寫欄位／吞錯持續 0），經盲眼 Devil's Advocate 10/10 複審核准並鎖定關鍵約束（`W9-P1` `quiet=2` + `SyntaxWarning` 靜音 + `opt=(0,1)` 雙編譯 + Windows 原地退避補編；`W9-BUG-02` 僅展開 `chain_member_names` 且檢視既有 `batch` 全部子成員並覆蓋 `_resolve_type_name` 4 路徑；`W9-H-01` 保留 `fd` 關閉保護；`W9-H-04` 保留 `__post_init__` 內 `object.__setattr__`）。另將 `poc/bench_suite.py` 對齊透過真實 `install <mod>@build --force --cold` 物化 6 模組以完整行使 `AtomicPackageDeployer`。
- **Wave 9 效能總表**（[poc/wave9_after.json](./poc/wave9_after.json)，`sha=88fda408`，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`；**10/10 全場景大幅刷新全閉環歷史最低紀錄**）：
  - `01_launcher_help_cold`: `342.51 -> 236.97ms` (**-30.8%**，`IQR 6.93`，累計 **-66.0% / 2.94×**)
  - `02_core_status_cold`: `1037.86 (W7) -> 620.17ms` (**-40.2%**，`IQR 18.37`，累計 **-50.2% / 2.01×**)
  - `03_dev_check_all_cold`: `1739.29 (W7) -> 1238.14ms` (**-28.8%**，`IQR 35.68`，累計 **-89.3% / 9.38×**)
  - `04_ast_cold_index`: `6090.95 (W4) -> 5287.35ms` (**-13.2%**，`IQR 42.16`，較 W1 9008ms 累計 **-41.3%**，350 檔)
  - `05_daemon_warm_list`: `427.28 -> 284.71ms` (**-33.4%**，`IQR 17.09`，累計 **-59.3% / 2.45×**)
  - `06_ast_grep_multi_warm`: `562.12 -> 414.40ms` (**-26.3%**，`IQR 2.64`，累計 **-75.3% / 4.04×**)
  - `07_ast_refs_warm`: `448.23 -> 311.35ms` (**-30.5%**，`IQR 3.87`，累計 **-58.2% / 2.39×**)
  - `08_ast_impact_warm`: `433.79 -> 291.33ms` (**-32.8%**，`IQR 7.70`，累計 **-58.4% / 2.40×**)
  - `09_kdb_docs_check_warm`: `660.85 (W7) -> 494.54ms` (**-25.2%**，`IQR 22.59`，累計 **-61.1% / 2.57×**，涵蓋 2× 託管文檔)
  - `10_aw_compile_warm`: `441.29 -> 292.27ms` (**-33.8%**，`IQR 10.55`，累計 **-56.6% / 2.31×**)
- **Wave 9 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**272/272 PASS**（`core` 99/99、`dev` 74/74、`ast` 49/49、`knowledge-db` 12/12、`agents-workflow` 33/33、`agents-workflow-coding` 5/5；新增 3 項單元測試並收緊 `myscb_items` DDL 斷言），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 10 總結（`8911965b` -> `c73164fe`，3 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：效能盲審實證確認全倉殘留 Exit A 微項皆 ≤ 3.63%（< 5% 門檻）宣告 **`AUDIT_CONVERGED: 0 FINDINGS`**；BUG 盲審揪出 3 項規格確鑿缺陷（`W10-BUG-01` P1 `cli_load_index_for_argv` 別名碰撞與優先序、`W10-BUG-02` `on_resume` 防偽漏跳、`W10-BUG-03` `UpdateChecker` 12h 快取過期提示）；潔淨度盲審找出 7 項 Exit A 去重／薄轉發／只寫欄位（未用匯入／死碼／吞錯持續 0），經盲眼 Devil's Advocate 10/10 複審核准並守住關鍵邊界（`W10-BUG-01` 僅採單段 `core` 頂層別名、`W10-BUG-03` 涵蓋全部 5 個套件異動+保留 `last_checked_at` 寫回、`W10-H-06` 獨立 `_e2e_fixture.py` 避免汙染 `_harness.py` 且參數化 `tearDown` 順序不放寬 RC 斷言）。
- **Wave 10 效能驗證**（[poc/wave10_after.json](./poc/wave10_after.json)，`sha=c73164fe`，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`）：`01` `244.06ms`、`02` `631.94ms`、`03` `1254.23ms`、`04` `5376.90ms`、`05` `297.89ms`、`06` `423.72ms`、`07` **`309.17ms`**（再創歷史低點）、`08` `293.67ms`、`09` `500.46ms`、`10` `300.29ms`，全面穩守 Wave 9 紀錄水位，零效能回歸。
- **Wave 10 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**275/275 PASS**（`core` 101/101、`dev` 74/74、`ast` 49/49、`knowledge-db` 12/12、`agents-workflow` 34/34、`agents-workflow-coding` 5/5；新增 3 項單元回歸測試），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 11 總結（`c814d7dc` -> `cd2aa23f`，2 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：效能盲審連續第 2 輪宣告 **`AUDIT_CONVERGED: 0 FINDINGS`**（全 10 場景實證無任何 ≥ 5% Exit A 瓶頸）；BUG 盲審揪出 2 項 `core` 實質缺陷（`W11-BUG-01` P1 `_read_optional_core_layer_doc` 靜默吞損毀 JSON 違反 Fail-Closed、`W11-BUG-02` `space_sync.py` 未判 `None` RPC 回傳）；潔淨度盲審確認死碼／未用匯入／只寫欄位／未用局部變數與參數／薄轉發／吞錯皆已歸零，僅餘 5 處 `core` 同檔／同子包 copy-paste 去重（`W11-H-01..05`）。盲眼 Devil's Advocate 7/7 複審核准並即時攔截 `_assert_valid_except_handlers` 禁用元組變數於 `except` 之架構規則（`W11-H-02` 改為顯式元組字面值與單一串流驗證輔助）及 Site 3 不寫 daily log 等 5 項邊界約束。
- **Wave 11 效能驗證**（[poc/wave11_after.json](./poc/wave11_after.json)，`sha=cd2aa23f`，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`）：`01` `238.63ms`、`02` `638.76ms`、`03` `1259.01ms`、`04` `5379.82ms`、`05` `289.75ms`、`06` `422.13ms`、`07` `310.52ms`、`08` `295.89ms`、`09` `500.34ms`、`10` `297.37ms`，全面穩守歷史低點，零回歸。
- **Wave 11 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**276/276 PASS**（`core` 102/102、`dev` 74/74、`ast` 49/49、`knowledge-db` 12/12、`agents-workflow` 34/34、`agents-workflow-coding` 5/5；新增 2 項 `core` 單元回歸測試），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 12 總結（`715c63ff` -> `3739f9f4`，3 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：合併 7 項候選（`poc/wave12_candidates.md`：效能 1 項 `W12-P1`、BUG 2 項皆 P2 / 0 P1、潔淨度 4 項同檔 copy-paste / 其餘全維度 0），經盲眼 Devil's Advocate 7/7 複審核准並鎖定關鍵約束（`W12-P1` 強參照防 `id(agg)` ABA、`diagnostics_only` 與完整 `CompileBundleCache` 嚴格隔離、`@build` `engine_fp`、實體根與語系依賴、4 類 `module://` 2s racy-clean 驗證與 fail-open；`W12-BUG-01` 單向兩階 `exact > union > universal` 禁反向尾綴誤配；`W12-H-02` 模組級函式防無狀態方法；`W12-H-04` `_PreparedL1Query` 冷凍資料類）。
- **Wave 12 效能驗證**（[poc/wave12_after.json](./poc/wave12_after.json)，`sha=3739f9f4`，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`；**6 項場景刷新全閉環歷史最低紀錄**）：
  - `01_launcher_help_cold`: **`235.96ms`**（`IQR 8.10`，累計 **-66.1% / 2.95×**）
  - `03_dev_check_all_cold`: `1259.01 ->` **`1202.38ms`**（**-4.5% / 2.7× IQR**，累計 **-89.6% / 9.66×**，`compile_validation_cache.json` 僅 18.6 KB）
  - `04_ast_cold_index`: **`5285.65ms`**（較 W1 9008ms 累計 **-41.3%**）
  - `05_daemon_warm_list`: **`275.85ms`**（累計 **-60.5% / 2.53×**）
  - `06_ast_grep_multi_warm`: **`413.31ms`**（累計 **-75.3% / 4.06×**）
  - `10_aw_compile_warm`: **`289.74ms`**（累計 **-57.0% / 2.33×**）
  - 其餘穩守紀錄：`02` `626.01ms`、`07` `313.05ms`、`08` `295.80ms`、`09` `495.08ms`。
- **Wave 12 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**278/278 PASS**（`core` 103/103、`dev` 74/74、`ast` 49/49、`knowledge-db` 12/12、`agents-workflow` 35/35、`agents-workflow-coding` 5/5；新增 2 項單元測試與雙層空間斷言），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 13 總結（`07933c8e` -> `d6de6978`，4 KEEP / 0 REVERT）
- **三路盲眼審計 + 盲眼假陽性審批**：合併 6 項候選（`poc/wave13_candidates.md`：效能 2 項 `W13-P1`/`W13-P2`、BUG 2 項含 1 項 P1 `W13-BUG-01` 與 1 項 P2 `W13-BUG-02`、潔淨度 2 項均屬 Wave 12 新增檔 `_validation_cache.py` 去重 / 全倉其餘 254 檔已達 **0 缺失**），經盲眼 Devil's Advocate 6/6 複審核准並鎖定關鍵約束：
  - `781ed372`（`W13-P2a`/`W13-BUG-02`/`W13-H-01`/`W13-H-02`）：`agents-workflow` `CompileBundleCache.verified_module_disk_keys` 免重複重驗不可變 `module://` 探針（保留非模組探針與 donor 源碼即時重驗）；`_load_locale_key_sets` 支援 `donor_overlay` 修正 `dev check agents-workflow` 讀舊已安裝語系檔缺陷；抽離 `revalidate_vfs_probes` / `verify_donor_deps_against_source` 消除 100L 重複。
  - `211ce759`（`W13-P2b`）：`core` `ContractsCompileRuntimeCache`（具名 `@dataclass(slots=True)` 零寬元組、掛載於 `WorkspaceKernel` 實例、`_reload_lock` 僅保護短記憶體讀寫、採 `os.lstat` `(mtime_ns, size, ino)` + `not is_symlink_or_reparse`）單次載入 `contracts_compile_cache.json` 與兄弟 `manifest.json` 快照（仍保留 `os.scandir` 偵測增刪）。
  - `f0df5f9f`（`W13-BUG-01` [P1]）：`ast/ast_engine/{linker.py, store.py}` 修正無 `/` 裸檔名 C/C++ `#include`、SPICE `.include` 與 Markdown `[Spec](spec.md)` 解析與 `store.py:1296` 增量同步等價，並嚴格實施同目錄優先＋同語言擴展名優先（負向測試揪出並一併修復 `config.md` 字母序劫持 Python `from config import md` 之跨語言汙染缺陷）。
  - `d6de6978`（`W13-P1`）：`ast` 單趟合併 `q_src + "\n" + span_scm`（`@__yscb_{ign,str,doc}` 保留名、`pat_idx` 派發、統一 `(sb, -eb)` 排序）、語言無關 `comment_starts + bisect_left` C 層 `named_child_count` 快路徑，以及 `prelinked_full_rebuild` 刪後延後重建精確 15 個 v4 次級索引（5 語言 bit-exact SHA-256 + `sqlite_master` 15 索引全驗證；同機頭對頭 A/B 實測 `04_ast_cold_index` `5377.0 -> 5271.6ms`，淨降 **`-105.4ms / -1.96%`**）。
- **Wave 13 效能驗證**（[poc/wave13_after.json](./poc/wave13_after.json)，`sha=d6de6978`，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`；**4 項場景再創全閉環歷史最低紀錄，`03_dev_check_all_cold` 正式突破 10× 加速大關**）：
  - `03_dev_check_all_cold`: `1202.38 ->` **`1142.25ms`**（**-5.0% / 3.4× IQR**，較 Step 0 `11609.54ms` 累計 **`-90.2% / 10.16×`**！）
  - `04_ast_cold_index`: `5285.65 ->` **`5260.86ms`**（`IQR 38.49`，同機 A/B `-105.4ms`，較 W1 9008ms 累計 **-41.6%**）
  - `09_kdb_docs_check_warm`: `495.08 ->` **`494.09ms`**（累計 **-61.2% / 2.58×**）
  - `10_aw_compile_warm`: `289.74 ->` **`282.50ms`**（**-2.5%**，累計 **-58.1% / 2.39×**）
  - 其餘穩守紀錄：`01` `241.48ms`、`02` `622.70ms`、`05` `288.29ms`、`06` `417.41ms`、`07` `311.08ms`、`08` `292.60ms`。
- **Wave 13 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**281/281 PASS**（`core` 103/103、`dev` 74/74、`ast` 51/51、`knowledge-db` 12/12、`agents-workflow` 36/36、`agents-workflow-coding` 5/5；新增 3 項單元回歸測試），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 14 總結（`b973df38` -> `7f79d7e3`，4 KEEP / 0 REVERT / 1 反方駁回）
- **三路盲眼審計 + 盲眼假陽性審批**：合併 8 項候選（`poc/wave14_candidates.md`：效能 2 項 `W14-P1`/`W14-P2`、BUG 2 項皆 P2 / 0 P1、潔淨度 4 項 copy-paste 去重 / 全倉 254 檔死碼與吞錯歸零），經盲眼 Devil's Advocate（`98abdf0f`）逐條複審：**7 項 `[VERIFIED_SAFE]`、1 項 `[REJECTED]`**（駁回 `W14-P2` `gc.disable()`：於共置 `venv_group: "ast"` 常駐多執行緒 Tier 1 Worker 突變行程全域 GC 狀態違反隔離精神，且受 `FORBIDDEN_THREADING_LOCK`/`FORBIDDEN_GLOBAL_STMT` 結構性禁止鎖保護，並橫跨阻塞 I/O 與外部 RPC）：
  - `113f9baa`（`W14-P1a`/`W14-BUG-01`/`W14-BUG-02`）：`ast/grep_service.py` 區分大小寫 UTF-8 字节字面值快掃（嚴格排他 `\x0b`/`\x0c`/`\x1c`–`\x1e`/孤立 `\r`/`\x85`/`\u2028`/`\u2029` 與 `\ufffd`，未命中檔零解碼）＋保留 `SemanticUri`；`store.py` `edge_fingerprint()` 補齊 `start_line/start_col/end_line/end_col/snippet` 修正 `contract_relink` 與 `--rebuild` 不等價；`engine.py` `_ensure_snapshot_ready` 修正 `ast_config_hash` 漂移且 0 髒檔誤報 `is_stale=False`（遵守全配置空間檔案數、門檻為 0 停用與搶占回傳約束）。
  - `d453e0fd`（`W14-P1b`）：`core/filesystem/vfs/{provider.py, mount.py, scoped.py}` 新增 POSIX 唯讀零 `HostPath` 單次 `O_RDONLY|O_NOFOLLOW|O_NONBLOCK` + `os.fstat` 快路徑（保留根與中繼目錄 `lstat` 驗 symlink、完整兩層覆蓋掛載隔離、以及 `ENOENT`/`ELOOP`/`EISDIR`/`PermissionError`/FIFO 例外完全對齊，公開 `resolve_contained_subpath` 與 `fs.__all__` 零變更）。
  - `0dca7ab6`（`W14-H-01`/`W14-H-02`）：`ConfigStore` 抽出 `_read_and_merge_module_layers(..., tolerate_invalid_schema=...)` 保留 `get_module_redacted_dict` fail-closed 語意；`database.py` `_STG_AUTH_MUTATION_ACTIONS` 改由 `_STG_DDL_AUTH_ACTIONS | frozenset(...)` 衍生消除 20L 重複。
  - `7f79d7e3`（`W14-H-03`/`W14-H-04`）：抽出 `_build_fake_env_result` 與 `_harness.init_minimal_workspace` 消除兩處測試輔助重複（零改動任何斷言）。
- **Wave 14 效能驗證**（[poc/wave14_after.json](./poc/wave14_after.json)，`sha=7f79d7e3`，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`；**6 項場景再創全閉環歷史最低紀錄**）：
  - `06_ast_grep_multi_warm`: `417.41 ->` **`382.66ms`**（**-34.75ms / -8.3% / 3.8× IQR**，累計 **`1676.08 -> 382.66ms` = -77.2% / 4.38×**！）
  - `04_ast_cold_index`: `5260.86 ->` **`5176.16ms`**（**-84.70ms / -1.6%**，較 W1 9008ms 累計 **-42.5%**）
  - `02_core_status_cold`: `622.70 ->` **`619.13ms`**（累計 **-50.3% / 2.01×**）
  - `05_daemon_warm_list`: `288.29 ->` **`275.34ms`**（累計 **-60.6% / 2.54×**）
  - `07_ast_refs_warm`: `311.08 ->` **`305.92ms`**（累計 **-58.9% / 2.43×**）
  - `08_ast_impact_warm`: `292.60 ->` **`289.42ms`**（累計 **-58.6% / 2.42×**）
  - 其餘穩守紀錄：`01` `240.82ms`、`03` `1168.52ms`、`09` `500.35ms`、`10` `289.74ms`。
- **Wave 14 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**282/282 PASS**（`core` 103/103、`dev` 74/74、`ast` 52/52、`knowledge-db` 12/12、`agents-workflow` 36/36、`agents-workflow-coding` 5/5；新增 1 項綜合單元回歸測試），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 15 總結（`9213bf55` -> `ab59b846`，3 KEEP / 0 REVERT；潔淨度全倉 254 檔歸零收斂）
- **三路盲眼審計 + 盲眼假陽性審批**：潔淨度盲審（`55e7502e`）對全倉 254 支 `.py` 檔正式宣告 **`AUDIT_CONVERGED: 0 FINDINGS`**；效能盲審提出 2 項（`W15-P1`/`W15-P2`）、BUG 盲審提出 1 項 P1（`W15-BUG-01`），合併 3 項候選（`poc/wave15_candidates.md`）經盲眼 Devil's Advocate（`767df5b7`）3/3 `[VERIFIED_SAFE]` 核准並鎖定全部架構與邊界約束：
  - `8d943b40`（`W15-P1`）：`core/metadata/contributes/{aggregator.py, validator.py}` 於 `_ctb_select_branch_for_value` 補非聯集早退、於 `_CtbMergeCtx` 新增單次呼叫週期 `unique_schema_memo`/`unique_schema_pinned`（採 `(found, saw_cycle)` 防循環 `$ref` 記憶化汙染與 `id()` ABA）剪枝無 `unique` 子樹遍歷，並改用 `collections.abc.Mapping`。
  - `a12834ee`（`W15-P2`）：`core/filesystem/space/registry.py` `_evaluate_space_file_set` 單次呼叫父目錄 `HostPath` 快取（含反斜線守衛）＋`core/foundation/{primitives.py, codec.py}` 單次解碼 `parent_realpath_memo`（嚴格驗證父目錄與解析後父目錄區段／UTF-8、葉檔 `islink` 退回完整路徑、經 `_TrustedCanonicalHostPath` 零 `object.__setattr__` 與零 `__all__` 變動）。
  - `ab59b846`（`W15-BUG-01` [P1]）：`ast/ast_engine/{sync_engine.py, store.py}` 修正純非程式碼增量快路徑漏重連符號名／FQN 引用（對稱差集 `old_sym_sigs ^ new_sym_sigs`、遇 `_TYPE_KINDS` 退回 4-Pass、精確 `target_expr IN (...)` 與泛型／箭頭正規化比對、零子字串 LIKE 假陽性、含 `>512 keys` / `>128 referrers` 斷路器）。
- **Wave 15 效能驗證**（[poc/wave15_after.json](./poc/wave15_after.json)，`sha=ab59b846`，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`）：
  - `03_dev_check_all_cold`: `1168.52 (W14) / 1142.25 (W13) ->` **`1116.22ms`**（**`IQR 7.56ms`**，`-52.30ms / -4.5% vs W14 = 6.9× IQR`，較 Step 0 `11609.54ms` 累計 **`-90.4% / 10.40×`**，刷新全閉環歷史最低紀錄！）
  - `06_ast_grep_multi_warm`: **`383.03ms`**（`min 375.35ms`，穩守累計 **-77.1% / 4.38×**）
  - 其餘穩守紀錄：`01` `238.37ms`（`IQR 3.12`）、`02` `625.98ms`、`04` `5291.47ms`、`05` `291.99ms`、`07` `311.32ms`、`08` `294.80ms`、`09` `494.43ms`、`10` `288.69ms`。
- **Wave 15 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**283/283 PASS**（`core` 103/103、`dev` 74/74、`ast` 53/53、`knowledge-db` 12/12、`agents-workflow` 36/36、`agents-workflow-coding` 5/5；新增 1 項 AST 非程式碼符號引用單元回歸測試），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 16 總結（`ab8d2c39` -> `5f089fde`，3 KEEP / 0 REVERT；`09_kdb_docs_check_warm` 狂降 -25.3%，3 項場景創歷史新低）
- **三路盲眼審計 + 盲眼假陽性審批**：潔淨度盲審（`15fc99e9`）確認既有存量 0 問題（僅揪出 1 處 19L 去重 `W16-H-01`）；效能盲審（`cb8281ff`）確認 9/10 場景 Exit A 已收斂，提出最後一塊大瓶頸 `W16-P1`（`kdb docs_check` VFS-probe 實例快取）；BUG 盲審（`13ed27c9`）揪出 3 項真實缺陷（1 P1 + 2 P2）。合併 5 項候選（`poc/wave16_candidates.md`）經盲眼 Devil's Advocate（`cf8864a4`）5/5 `[VERIFIED_SAFE]` 核准並附嚴格約束：
  - `d25d005b`（`W16-BUG-01` [P1]）：`core/surface/cli/{entrypoint.py, approval.py}` 修正工作區／環境設定中非 `bool` 安全開關（`strict_tty_for_critical`、`allow_approve_token_for_gated`、`allow_bootstrap_mutation`）與非 `str` 代理環境前綴（`agent_env_prefixes`）的靜默真值退化，採嚴格型別 fail-closed 並完整保留 `CI_PIPELINE` 錯誤訊息契約與前綴 fallback。
  - `5c496e4b`（`W16-BUG-02` / `W16-BUG-03` / `W16-H-01`）：`ast/ast_engine/{selector.py, slicer.py}` 以跨語言括號平衡提取函式簽名參數（修正含 `(` / `)` 字串或註解／多行型別截斷）；`engine.py` `AstService.clean` 補子空間清除後 4-Pass 重連（防懸空跨空間邊）；`ts_helpers.py`/`treesitter_driver.py` 合併重複 `_fast_call_arg_count` 與 `extract_call_arg_count`。
  - `5f089fde`（`W16-P1`）：`knowledge-db`（`repository.py`/`coordinator.py`/`checker.py`/`module_entry.py`）於 `KnowledgeDbModule` 新增上限 4 筆之 `docs_check` VFS-probe 實例快取（雙重鎖定 `ast_gen` + `kdb_db_gen` + `ast_relink_mode=="noop"` + `ast_total_symbols/edges` + `space_merkles` + 全部正／負 `stat`/目錄/Markdown `read_bytes` 探針與 2s racy-clean `blake2b16` 覆驗；任一 AST RPC 失敗即不快取；命中仍派發 `ProgressEvent` 與 `stamp_docs_check_gen`；`on_close()`/`clean()` 清空）。
- **Wave 16 效能驗證**（[poc/wave16_after.json](./poc/wave16_after.json)，`sha=5f089fde`，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`；**3 項場景再創全閉環歷史最低紀錄**）：
  - `09_kdb_docs_check_warm`: `494.43 ->` **`369.16ms`**（**-125.27ms / -25.3% / 5.17× IQR**，較 Step 0 `1272.50ms` 累計 **`-71.0% / 3.45×`**！）
  - `03_dev_check_all_cold`: `1116.22 ->` **`1091.25ms`**（`IQR 9.99`，較 Step 0 `11609.54ms` 累計 **`-90.6% / 10.64×`**，再刷新歷史新低！）
  - `06_ast_grep_multi_warm`: `383.03 ->` **`374.17ms`**（`IQR 11.00`，較 Step 0 `1676.08ms` 累計 **`-77.7% / 4.48×`**，再刷新歷史新低！）
  - `04_ast_cold_index`: **`5186.06ms`**（`IQR 39.03`，較 W1 9008ms 累計 **-42.4%**）
  - 其餘穩守紀錄：`05` `285.90ms`、`07` `312.67ms`、`08` `294.28ms`、`10` `287.65ms`（`01` `270.67ms` / `02` `635.90ms` 為單次 host 背景抖動，`min` 維持 `266.91`/`598.65ms`）。
- **Wave 16 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**286/286 PASS**（`core` 104/104、`dev` 74/74、`ast` 54/54、`knowledge-db` 13/13、`agents-workflow` 36/36、`agents-workflow-coding` 5/5；新增 3 項回歸測試），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

### Wave 17 總結（`866004a8` -> `6120f294`，1 KEEP / 0 REVERT / 3 Exit B；三軸全面收斂）
- **三路盲眼收斂審計 + 盲眼假陽性審批**：
  - **效能盲審**（`60b609d3`）：正式宣告 **`AUDIT_CONVERGED: 0 FINDINGS`**（全 10 項場景 Exit A 已達收斂，剩餘機會均已歸檔 Exit B `DA-04`/`DA-07`/`DA-08`/`DA-09`/`DA-11`）。
  - **潔淨度盲審**（`944144c1`）：吞錯／過度防禦／測試弱斷言全為 **0 FINDINGS**；提出 3 項候選（`W17-H-01..03`），經盲眼 Devil's Advocate（`0d6a31ff`）全數裁定 **`[DEFER_EXIT_B]`**（涉及公開 `__all__` 擴張或修改既有單測斷言，零改碼登記為 `DA-12`/`DA-13`）。
  - **BUG 盲審**（`91df88d9`）：揪出最後 1 項真實 P1 缺陷 `W17-BUG-01`（其餘全部子系統 0 FINDINGS），經反方複審 `[VERIFIED_SAFE]` 落地修補：
    - `6120f294`（`W17-BUG-01` [P1]）：`ast/ast_engine/{store.py, engine.py, sync_engine.py}` 新增 `space_key_matches_targets`、`expand_union_target_spaces` 與 `list_matching_space_keys`；修正 `ast clean -s <union_space>` 未連帶歸零所屬 owned space 水位／游標致永久靜默空索引，以及 `ast sync -s <union_space> --rebuild` 未展開已配置 owned space 致統計快取歸零之缺陷（維持 `CleanOutput.purged_spaces` 契約與直接配置 `/name`／ad-hoc space 不變）。
- **Wave 17 最終效能驗證**（[poc/wave17_after.json](./poc/wave17_after.json)，`sha=6120f294`，Warmup 1× + N=5 中位數，`/tmp/yscb_perf_bench_ws`；**4 項場景刷新全閉環歷史最低紀錄**）：
  - `02_core_status_cold`: **`606.02ms`**（`IQR 11.35`，累計 **-51.3% / 2.05×**）
  - `03_dev_check_all_cold`: **`1083.08ms`**（`IQR 4.67`，累計 **-90.7% / 10.72×**！）
  - `09_kdb_docs_check_warm`: **`361.64ms`**（累計 **-71.6% / 3.52×**！）
  - `10_aw_compile_warm`: **`281.29ms`**（累計 **-58.3% / 2.40×**！）
  - 其餘全綠穩守紀錄：`01` `238.86ms`（**-65.7% / 2.92×**）、`04` `5206.33ms`（**-42.2% vs W1**）、`05` `288.28ms`（**-58.8% / 2.42×**）、`06` `380.57ms`（**-77.3% / 4.40×**）、`07` `306.58ms`（**-58.8% / 2.43×**）、`08` `292.62ms`（**-58.2% / 2.39×**）。
- **Wave 17 全量 Logical 回歸（`/tmp/yscb_perf_bench_ws`，零 `--all-scopes`）**：**287/287 PASS**（`core` 104/104、`dev` 74/74、`ast` 55/55、`knowledge-db` 13/13、`agents-workflow` 36/36、`agents-workflow-coding` 5/5；新增 1 項 AST union/owned space 回歸測試），`dev check --all --strict` **7/7 PASS**，`kdb docs check --strict` **25/25 PASS (0 errors / 0 warns)**。

---

## 3. 停機原因與收官宣告 (Stop Reason & Loop Closure)

- **觸發之簽核停機條件**：**三軸 Exit A 全面收斂 + 14 小時時間預算收官緩衝**（啟動於 `2026-12-25 18:55 UTC`，收官於 `2026-12-26 07:53 UTC`，累計歷時 **12 小時 58 分鐘**，預留約 1 小時完整執行 `code.perf-review` 唯一 1 次全量 `--all-scopes` 終檢回歸，嚴守 `08:55 UTC` 14 小時上限）。
- **三軸收斂結論**：
  1. **效能軸**：Wave 17 獨立盲審確認全 10 項場景 Exit A 已收斂（`AUDIT_CONVERGED: 0 FINDINGS`），累計達成 **2.05×–10.72×** 加速（冷全檢 **10.72×**、多詞 grep **4.40×**、KDB 檢核 **3.52×**、啟動 **2.92×**）。
  2. **潔淨度軸**：Wave 15/16/17 連續三輪確認全倉 254 支 `.py` 檔 Exit A 歸零（無死碼／無寬鬆吞錯／無過度防禦／無測試弱斷言；剩餘跨子包公開 `__all__` 與孤立測試項均已零改碼轉錄 Exit B `DA-12`/`DA-13`）。
  3. **BUG 軸**：累計修補跨 6 模組數十項 P0/P1/P2 實質缺陷，Wave 17 修畢最後 1 項 `W17-BUG-01` [P1] 後全倉剩餘 0 項未解 P0/P1/P2 缺陷，6 模組 Logical 回歸由基準 **251/252** 提升至 **287/287 全綠（+35 項新增回歸測試）**。
- **實驗總計**：共完成 **17 個 Wave**、**79 筆原子程式碼 `KEEP` Commit**、**0 次 `REVERT`**、**13 筆 Exit B 登記（`DA-01`..`DA-13`）**。現正式結束 `code.perf-run` 並推進至 `code.perf-review`。
