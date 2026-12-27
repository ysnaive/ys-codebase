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
| W1 | 11:27 | Profiling + Exit A | `gdrive-workspace/{_prof,reconciler}.py` | 補齊零開銷 `_prof.py` 剖析埋點、實作單路徑 `sync <path>` 遠端樹剪枝與 `ProgressEvent` 進度回報 | Live `sync docs/README.md --dry-run`: `60,150ms -> 3,142ms (-94.8%, 19.1×)`；合成單路徑 `net_calls`: `95 -> 7 (-92.6%)`；`status` CLI P50 `312.0ms -> 310.2ms` (零開銷)；黑盒 Self 拆解完畢 | Passed (17/17) | KEEP | `7b263c50` |
| W2 | 11:57 | Exit A + Profiling + BUG + Hygiene | `gdrive-workspace/{drive_client,classifier,remote_state,state_store,quarantine,reconciler,watcher,git_probe,module_entry}.py` | BFS 批次列舉 `list_children_batch`、預編譯分類器、重複根列舉/無異動狀態檔/SQLite N+1 消除，並修復 5 項 P0 與 11 項 P1 實證缺陷 | Live 全倉 `sync --dry-run`: `60,738ms -> 7,062ms (-88.4%, 8.6×)`；單路徑 `sync`: `3,142ms -> ~2,550ms`；`status` Task `209.4ms -> 102.3ms (-51.1%)`（CLI P50 `312.0ms -> 281.0ms`）；合成 `status`/`full`/`single`: `-51.4%`/`-57.6%`/`-63.8%` | Passed (20/20) | KEEP | *(本波提交)* |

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
- **裁決理由**：**KEEP** — 達成 19.1× 單路徑實機加速、零退化揭露全模組 X 光黑盒，並完成大批量進度回報（commit `7b263c50`）。

### W2 / Wave 2（優化審計第 1/3 波）：BFS 批次遠端掃描、預編譯分類器、SQLite/狀態短路與 P0/P1 全軸硬傷修復
- **剖析依據／反詰結論與變更內容**：
  - 三路 `no-ast-kdb` 盲眼探索（效能＋埋點／BUG／潔淨度）交由兩路獨立盲眼反方（`Devil's Advocate #1/#2`）逐條複審：0 筆假陽性；4 筆觸及契約／既測斷言分流 Exit B 登記至 `deferred_audit.md`（`DA-01`~`DA-04`）；其餘全部確認 Exit A 落地：
  - **效能與 Profiling 埋點**：① `DriveClient.list_children_batch`（Drive v3 複合 OR 查詢，限 `<=25` IDs 且 `<=2048` 字元）搭配 `_scan_remote_subtree` 逐層 BFS；② `scan_remote_tree` 透傳 `state_entries` 消除 `RemoteState/Load` 重複根目錄列舉；③ `CompiledEligibilityClassifier`（無進程全域快取）＋ `normalize_rel_path` ASCII/POSIX 快路徑 ＋ baseline 迴圈跳過已知本地路徑；④ `rule == "equal"` 無變更零 SQLite 寫入與批次交易（`upsert_baselines_batch`/`delete_baselines_batch`）；⑤ `commit_state_mutations_with_verify` 位元組等價短路免無謂重傳與 `sleep(0.15)`；⑥ 單路徑同步先篩 `filtered_paths` 再跑 `resolve_branch_keys`、移除 `compute_status(remote=True)` 重複呼叫、預填 `folder_cache` 與隔離夾快取、延遲 `probe_case_sensitive_fs`（僅有 casefold 候選才探測）與消除重複 `read_watermarks_snapshot`；⑦ 補齊 `drive_client.py`、`compute_status`、`ScanLocal`、`run_reconcile`、`module_entry.py` 與 `watcher.py` 細粒度 `prof_scope`。
  - **P0/P1 BUG 與潔淨度修復**：① 修復首次非預設分支上傳未更新 `tree.overlay_files` 致蒸發誤刪分支夾（並於蒸發前實查空夾與 `can_trash`）；② 修復功能分支誤刪 `base_branch` 基準表（僅於遷移至 `base_branch` 刪 `active_branch`）；③ 修復 overlay 等價蒸發未先取消殘留墓碑（延遲至 commit 後 `trash_file`）；④ 修復分支刪除同時存在 `main`＋`overlay` 之檔漏寫墓碑與 `--prefer local` 錯寫雜湊；⑤ 修復重複狀態檔提前隔離丟失風險與並發驗證同 `q` 不同 `s` 漏檢，且 `--pull` 保留既有 `pending_pushed_sha`；⑥ 補齊 `.gitignore` 隔離對稱保護、Shared Drive `list_changes` 移除非法 `corpora=drive`、背景 `@on_event`/`@periodic` 疊加 `@task(lock="gdws:sync")` 與 UUID 暫存檔、Windows `os.name == "nt"` 自動偵測與 `--prefer remote` staging 原子落盤、`main` 分支延遲 `.gitignore` 快轉備份、watcher 偵測移入 `.trash/` 與根狀態更新、`clean` 嚴格時間戳正則與 RFC 3339 回退、`init` 先檢 `--rebind` 再寫遠端、統一跨路由 `CASE_COLLISION`、修正非共置 `resolve_workspace_uri`／Step 0 跨分支隔離／續傳父夾校驗、`drive_client.py` 異常回應 Fail-Closed、重複夾防 `None == None` 與唯讀告警、修復 `--dry-run --prefer` 預覽計數、清理過時文案並移除死碼 `is_sync_eligible`。
- **量測數據（多輪中位數＋`item_count=611`）**：
  - 實機全倉 `sync --dry-run --profile`：**`60,738.11 ms -> 7,062.45 ms`（-88.4%，8.6× 加速）**，`ListChildrenBatch` 10 批 `5,003ms`，`Task Self` `60,392.7ms -> 2.90ms`（99.995% 黑盒解除）。
  - 實機單路徑 `sync docs/README.md --dry-run --profile`：`3,141.51 ms -> ~2,550 ms`（累計自 Step 0 `60,150ms` 降 **-95.8%**；`GitProbe/BranchKeys` `46.84ms -> 5.49ms`）。
  - 實機離線 `status`（611 檔）：CLI P50 **`312.0ms -> 281.0ms`**（`-9.9%`）；Daemon Task **`209.37ms -> 102.33ms`（-51.1%）**，其中 `Classify` `46.65ms -> 5.80ms`（`-87.6%`）、`Normalize` `0.29ms`、`BaselineUnion` `32.0ms -> 0.18ms`、`Task Self` `85.26ms -> 2.06ms`（`-97.6%`）。
  - 合成基準（`items=611, dirs=80`）：`status_offline` **`105.91 -> 51.44ms` (-51.4%)**；`full_dry_run` **`140.87 -> 59.70ms` (-57.6%)**；`single_path_dry_run` **`142.52 -> 51.64ms` (-63.8%)**，`net_calls` **`95 -> 6` (-93.7%)**。
- **回歸驗證**：`dev check gdrive-workspace --strict` PASS（19 files, 0 fails/warns）；`dev test gdrive-workspace --all-scopes -j 2` PASS（**20/20**, +3 組新回歸測試，0 刪除斷言，0 ResourceWarning）；`@build` 熱部署與實機 `--profile` 通過。
- **裁決理由**：**KEEP** — 全倉 8.6× 加速、離線核心降 51.1%、並根除 5 項 P0 資料遺失／狀態機缺陷與 11 項 P1 缺陷。

---

## 3. 停機原因與收官宣告 (Stop Reason & Loop Closure)

Pending — 閉環執行中（上限：Wave 1 埋點＋體感波，外加最多 3 個優化審計 Waves，或單優化波 `P0=0 & P1=0` 提前收斂）。
