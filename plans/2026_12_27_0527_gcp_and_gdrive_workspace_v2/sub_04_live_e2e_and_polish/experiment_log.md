# 效能優化閉環實驗日誌 (Performance Experiment Log)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

> **閉環紀律**：每輪／波僅落地經實證與假陽性反詰複審通過之項目；達 KEEP 門檻建立獨立原子 Commit，未達標則 `REVERT` 代碼並保留本檔紀錄；若觸及底層業務邏輯、語意契約、Public API 或須放寬既有測試，立即觸發 Exit B 零改碼轉記至 `deferred_audit.md`。實驗進行期間 §3 留待收官時填寫具體停機原因。

---

## 0. Step 0 基線盤點與熱點表 (Baseline & Hotspot Inventory)

- **實驗隔離分支與基準 Commit**：分支 `perf/gdrive-workspace-loop`，切出自 `core_v2` commit `bf7c583b`（`YSCB_TEMP_LOOP_GOAL` 依契約不啟用；`.vscode/settings.json` 依開發者指示保留未暫存）。
- **量測環境與組態**：
  - 實機工作區（`item_count=611`，Linux container + `virtiofs` + Google Drive API v3）：warm CLI 1 預熱 + 5 輪中位數（P50）與 `--profile` 剖析樹。
  - 零網路抖動合成基準（`bench_gdws.py`：`items=611, dirs=80`，1 預熱 + 5 輪 P50，同步記錄 `net_calls` 網路往返計數）。
- **Step 0 基線數據與 Top 熱點排序**：
  1. **實機 `sync docs/README.md --dry-run --profile`（單檔路徑）**：`60,149.95 ms`（Task `60,059.28 ms` / 黑盒 Self `59,995.91 ms` = **99.9% 黑盒**；`Proc/Run` 2 次 `42.19 ms`、`core.space.files` `19.72 ms`）。
  2. **實機 `sync --dry-run --profile`（全倉 611 檔）**：`60,738.11 ms`（Task `60,655.13 ms` / 黑盒 Self `60,392.72 ms` = **99.6% 黑盒**）。
  3. **實機 `status`（離線 611 檔）**：CLI P50 **`312.0 ms`**（min `306.2`, max `392.9`）；`status --profile` Daemon Task `106.12 ms`（黑盒 Self `85.26 ms` = **80.3% 黑盒**，`core.space.files` `19.45 ms`）。
  4. **合成基準（`items=611, dirs=80`）**：`status_offline_p50 = 105.91 ms`｜`full_dry_run_p50 = 140.87 ms`（`net_calls = 95`）｜`single_path_dry_run_p50 = 142.52 ms`（`net_calls = 95`）。
  5. **Profiling 覆蓋率**：`yscb/source/gdrive-workspace/` 現為 **0 處**埋點（全黑盒）。

---

## 1. 迭代紀錄總表 (Iteration Summary Table)

| 輪次 | UTC 時間 | 類型 | 目標模組 / 符號 | 假設摘要 | 關鍵指標 (Before -> After) | 回歸守門 | 裁決 | Commit |
| :--- | :---: | :---: | :--- | :--- | :--- | :---: | :---: | :---: |
| W1 | 11:27 | Profiling + Exit A | `gdrive-workspace/{_prof,reconciler}.py` | 補齊零開銷 `_prof.py` 剖析埋點、實作單路徑 `sync <path>` 遠端樹剪枝與 `ProgressEvent` 進度回報 | Live `sync docs/README.md --dry-run`: `60,150ms -> 3,142ms (-94.8%, 19.1×)`；合成單路徑 `net_calls`: `95 -> 7 (-92.6%)`；`status` CLI P50 `312.0ms -> 310.2ms` (零開銷)；黑盒 Self 拆解完畢 | Passed (17/17) | KEEP | *(本波提交)* |

---

## 2. 逐輪／逐波詳細紀錄 (Per-Round / Per-Wave Detailed Notes)

### W1 / Wave 1（不計入上限 3 優化波）：零開銷 Profiling 埋點 + 單路徑遠端剪枝 + `ProgressEvent` 進度回報
- **剖析依據與變更內容**：
  - 新增 `gdrive_workspace/_prof.py`（比照 `knowledge-db/_prof.py` 走 Core `NullProfiler` 零開銷短路），於 `reconciler.py` 埋設 `ScanLocal`（`SpaceFiles`/`HashCacheLoad`/`ClassifyAndHash`/`HashCacheSave`）、`ScanRemote`（`ListRoot`/`ListRepo`/`BaseSubtree`/`OverlaySubtree`）、`RemoteState`（`Load`/`Commit`）、`GitProbe`（`Head`/`BranchKeys`/`LargeWarnings`）、`Reconcile`（`Step0Pending`/`Upload`/`Download`）與 `Status/BaselinesAndQuarantine` 細粒度 Span。
  - 於 `_scan_remote_subtree` / `scan_remote_tree` 新增 `path_filters` 與 `_dir_intersects_filters` 剪枝：單路徑 `sync <paths...>` 僅走訪匹配祖先目錄（保有同層級完整列表以維持大小寫碰撞與重複夾去重不變量，並於存在 pending 崩潰恢復列時自動回退全掃）。
  - 新增 `_emit_progress` 於遠端掃描（每 5 夾）、實質傳輸動作（`pull`/`push` 計數）與狀態提交回報 `ProgressEvent`。
  - 補強回歸測試 `test_path_scoped_remote_scan_pruning_progress_events_and_prof_zero_overhead`。
- **量測數據（多輪中位數＋`item_count=611`）**：
  - 實機 `sync docs/README.md --dry-run --profile`：`60,149.95 ms -> 3,141.51 ms`（**-94.8%，19.1× 加速**），X 光揭露細部耗時：`ScanRemote` `1,693ms`（`ListRoot 365ms`、`ListRepo 614ms`、`BaseSubtree 714ms`）、`RemoteState/Load` `1,175ms`、`ScanLocal` `73ms`、`GitProbe/BranchKeys` `47ms`。
  - 實機 `status` CLI P50（611 檔）：`312.0 ms -> 310.2 ms`（非剖析模式零開銷）；X 光揭露 `ScanLocal/SpaceFiles` `67.9ms`（Self `49.7ms`）、`ClassifyAndHash` `46.7ms`、`GitProbe/BranchKeys` `38.7ms`（`Proc/Run` 2 次 `34.2ms`）。
  - 合成基準（`items=611, dirs=80`）：`single_path_dry_run` `net_calls`: `95 -> 7`（**-92.6%**），`142.52ms -> 110.30ms`（`-22.6%`）；`status_offline`: `105.91ms -> 102.75ms`。
- **回歸驗證**：`dev check gdrive-workspace --strict` PASS（19 files, 0 fails/warns）；`dev test gdrive-workspace --all-scopes -j 2` PASS（**17/17**, 0 ResourceWarning）；`@build` 熱部署與實機 `--profile` 通過。
- **裁決理由**：**KEEP** — 達成 19.1× 單路徑實機加速、零退化揭露全模組 X 光黑盒，並完成大批量進度回報。

---

## 3. 停機原因與收官宣告 (Stop Reason & Loop Closure)

Pending — 閉環執行中（上限：Wave 1 埋點＋體感波，外加最多 3 個優化審計 Waves，或單優化波 `P0=0 & P1=0` 提前收斂）。
