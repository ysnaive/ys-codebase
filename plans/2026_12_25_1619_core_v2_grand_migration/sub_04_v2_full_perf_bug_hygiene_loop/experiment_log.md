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

---

## 2. 逐輪詳細紀錄 (Per-Round Detailed Notes)

*(Wave 1 啟動中，各輪詳細紀錄於執行時依序追加。)*

---

## 3. 停機原因與收官宣告 (Stop Reason & Loop Closure)

Pending — 閉環執行中（啟動於 2026-12-25 18:55 UTC）。
