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

---

## 3. 停機原因與收官宣告 (Stop Reason & Loop Closure)

Pending — 閉環執行中（啟動於 2026-12-25 18:55 UTC）。
