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
| W2 | 11:57 | Exit A + Profiling + BUG + Hygiene | `gdrive-workspace/{drive_client,classifier,remote_state,state_store,quarantine,reconciler,watcher,git_probe,module_entry}.py` | BFS 批次列舉 `list_children_batch`、預編譯分類器、重複根列舉/無異動狀態檔/SQLite N+1 消除，並修復 5 項 P0 與 11 項 P1 實證缺陷 | Live 全倉 `sync --dry-run`: `60,738ms -> 7,062ms (-88.4%, 8.6×)`；單路徑 `sync`: `3,142ms -> ~2,550ms`；`status` Task `209.4ms -> 102.3ms (-51.1%)`（CLI P50 `312.0ms -> 281.0ms`）；合成 `status`/`full`/`single`: `-51.4%`/`-57.6%`/`-63.8%` | Passed (20/20) | KEEP | `28365c8c` |
| W3 | 12:18 | Exit A + Profiling + BUG + Hygiene | `gdrive-workspace/{state_store,drive_client,remote_state,classifier,watcher,reconciler}.py`, `module_entry.py` | 狀態檔 `(file_id, sha256)` 本機原始位元組快取與記憶體預檢、三層頂部目錄批次預取、`--prefer remote` 墓碑解鎖、重複夾子孫阻斷、非法名/冒號防崩潰、Step 0 刪除清理與 Watcher 託管夾搬移偵測 | Live `status` CLI P50 `281.0ms -> 234.4ms (-16.6%, 累計 -24.9%)`；`ScanRemote` `6,036ms -> 5,641ms`（頂部 2 層 `ListRoot+ListRepo` 合併為 1 次 `PrefetchTopLevels 415ms`）；合成 `status`/`full`/`single`: `47.12ms`/`58.19ms (net 93)`/`49.86ms (net 5)`；狀態快取命中 0 網路下載 | Passed (23/23) | KEEP | `1b03223f` |
| W4 | 12:37 | Exit A + Profiling + BUG + Hygiene | `gdrive-workspace/{reconciler,classifier,drive_client,remote_state,watcher,quarantine,git_probe}.py`, `module_entry.py`, `configurable/config.project.json.tmpl` | 本機目錄拓撲快取扁平批次預取、`Drive/*` 單根剖析樹修復、離線 `status` `git check-ignore` 短路、分類器後綴/前綴 C 級快路徑與萬用字元修復、Drive 同名檔夾碰撞防崩潰、`clean`/`status --remote` 重綁與 Shared Drive 補齊 | Live 全倉 `sync --dry-run`: `7,344ms -> 6,618ms (累計 -89.1%, 9.2×)`；單路徑 `sync`: `2,526ms -> 2,104ms (累計 -96.5%, 28.6×)`；`status` Task `100.5ms -> 77.6ms (累計 -63.0%)`（`Classify 4.95 -> 2.52ms`）；合成 `status`/`full`/`single`: `45.88ms`/`53.56ms`/`47.10ms` | Passed (25/25) | KEEP | `f6ddf074` |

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
- **裁決理由**：**KEEP** — 全倉 8.6× 加速、離線核心降 51.1%、並根除 5 項 P0 資料遺失／狀態機缺陷與 11 項 P1 缺陷（commit `28365c8c`）。

### W3 / Wave 3（優化審計第 2/3 波）：狀態檔 SHA 快取、三層頂部預取與邊界狀態機硬化
- **剖析依據／反詰結論與變更內容**：
  - 三路 `no-ast-kdb` 盲眼探索（效能＋埋點／BUG／潔淨度）交由盲眼反方（`Devil's Advocate`）全數複審：0 筆假陽性、0 項 P0；`changes.list` 增量遠端樹快取因須 Schema v2 與雙游標設計分流 Exit B 登記至 `deferred_audit.md`（`DA-05`）；其餘 13.5 項 Exit A 依護欄全數落地：
  - **效能與 Profiling 埋點**：① `remote_state.py` 新增 `(file_id, sha256)` 本機原始 `canonical` 位元組快取（僅寫入 `allow_cache_write=True` 路徑並於讀取重驗 SHA-256，重複檔仍強制合併；穩態命中免 1 次 `DownloadSmall` `~0.9–1.5s`）＋ `is_remote_state_prune_noop` 記憶體預檢短路（不影響空 overlay 夾蒸發）；② `state_store.py` 新增 `WM_BASE_FOLDER_ID` 水印並於 `rebind_watermarks` 清零、`init`/`sync` 持久化，`scan_remote_tree` 透過單次 `list_children_batch` 併抓 `[root, repo, base]` 頂部三層並驗證 `file_id` 一致性（失配自動退回）；③ 透傳 `RemoteTreeSnapshot.quarantine_folder_id` 預填隔離夾快取，並將 `list_revisions` `pageSize` 調升至 `1000`；④ 補齊 `drive_client.py`（`ListChildren`/`StartPageToken`）、`remote_state.py`（`Commit` 子階段）與 `reconciler.py`（`FastForwardGitignore`/`QuarantineLocal`/`QuarantineRemote`/`Evaporate`）零開銷 `prof_scope`。
  - **BUG 與潔淨度修復**：① `--prefer remote` 於可寫雙向同步且下載落盤成功後取消分支活躍墓碑，解除墓碑衝突活鎖（`--pull` 維持唯讀不寫 Drive）；② `RemoteTreeSnapshot.duplicate_dir_prefixes` 記錄唯讀重複夾與可寫未合併子夾，同步阻斷 `run_reconcile` 與 `compute_status(remote=True)` 子孫路徑；③ `_scan_remote_subtree` 入口拒收含 `/`、`\`、控制字元或 `.`/`..` 之遠端檔名免遞迴污染，`_is_path_in_sync_space` 攔截 `ValueError` 使 Linux 遠端含 `:` 檔名不致崩潰，並全平台檢核 `is_illegal_posix_rel_path`；④ 修正 Step 0 `_flush_pending_baselines_step0` 對 `is_pending_delete` 的過期判定並帶 `was_delete=True` 清除殘留哨兵列；⑤ `AncestryNoiseFilter._known_managed_folders` 獨立於 `invalidate_all()` 確保託管夾搬移至 `.trash/` 必被偵測，且 `is_under_root` 僅視 404（`BUSINESS_FAILURE`）為 `False`、其餘網路／權限錯誤原樣重拋不毒化快取；⑥ 補齊 `state_store.py` `Sequence` 匯入、移除 `load_canonical_remote_state` 死包裝、統一 `norm_path_filters`（修復 `sync .`）並抽取共享 `_compute_precheck_blocks` 令 `status --remote` 與 `sync` 預檢對齊。
- **量測數據（多輪中位數＋`item_count=611`）**：
  - 實機離線 `status`（611 檔）：CLI P50 **`281.0ms -> 234.4ms`（-16.6%，累計自 Step 0 `312.0ms` 降 -24.9%）**，Daemon Task `100.50ms`。
  - 實機全倉 `sync --dry-run --profile`：`ScanRemote` **`6,036ms -> 5,641.22ms`（-6.5%）**，原本 `ListRoot`＋`ListRepo` 2 次串行 RTT 合併為 1 次 `PrefetchTopLevels`（`415.41ms`，11 次 list）；`base_folder_id` 預熱後可再併入第 3 層省 ~388ms，且可寫穩態下狀態檔 SHA 快取免 `DownloadSmall`（單測驗證 0 網路下載）。
  - 實機單路徑 `sync docs/README.md --dry-run --profile`：`2,526.29ms`（含冷 `gcp-support` 載入＋`ensure_token` `183.6ms`；不含一次性憑證初始化之 `ScanRemote` 僅 `1,170ms`，3 次 list）。
  - 合成基準（`items=611, dirs=80`）：`status_offline` **`51.44 -> 47.12ms` (-8.4%，累計 -55.5%)**；`full_dry_run` **`59.70 -> 58.19ms` (`net_calls` 95 -> 93，累計 -58.7%)**；`single_path_dry_run` **`51.64 -> 49.86ms` (`net_calls` 6 -> 5，累計 -65.0%)**。
- **回歸驗證**：`dev check gdrive-workspace --strict` PASS（19 files, 0 fails/warns）；`dev test gdrive-workspace --all-scopes -j 2` PASS（**23/23**, +3 組新回歸測試，0 刪除斷言，0 ResourceWarning）；`@build` 熱部署與實機 `--profile` 通過。
- **裁決理由**：**KEEP** — 狀態快取與頂部批次預取消除穩態關鍵網路 RTT、離線 `status` P50 續降 16.6%，並修復 5 項邊界狀態機／安全 BUG 與 5 項潔淨度問題（commit `1b03223f`）。

### W4 / Wave 4（優化審計第 3/3 波 — 收官波）：本機目錄拓撲快取扁平預取、剖析樹歸一、離線 `status` 短路與邊界收斂
- **剖析依據／反詰結論與變更內容**：
  - 三路 `no-ast-kdb` 盲眼探索（效能＋埋點／BUG／潔淨度）交由盲眼反方（`Devil's Advocate`）逐條複審：駁回 1 項假陽性（`ScopedVfs.move` 經查 `core/filesystem/vfs/{scoped,provider}.py` 已於全 3 路徑自動建立父目錄）、修正 1 項行號（`reconciler.py:1447`）、0 項新增 Exit B；其餘 9 項確認 Exit A 全數落地：
  - **效能與 Profiling 埋點**：① 新增本機目錄拓撲快取 `storage.local://@/cache/remote_folders.cache`（三鍵 `(root, repo, base)` 嚴格比對、僅可寫全掃寫入且限 `base_branch` 上限 2,000 筆、無異動免寫碟、重複夾合併自動失效），`scan_remote_tree` 以單組 `list_children_batch` 扁平預取快取子目錄（單路徑依 `_dir_intersects_filters` 篩選祖先夾合併為單次 HTTP），且 `poll_remote_periodic` 冷啟動自動播種 `AncestryNoiseFilter.known_managed_folders`；② 修復 `drive_client.py` 雙根剖析路徑（`"Gdws/Drive/..."` -> `"Drive/..."`，補齊 `Drive/GetFile` 與 `Drive/ListChanges`），並以 `Gdws/...` 包覆 `reconciler.py` 4 處裸呼叫與 `compute_status(remote=True)` `InitDriveId`；③ 離線 `compute_status` 於非預設分支先在記憶體評估 `dirty_base` vs `dirty_active`，僅對結果相異之 `ambiguous_paths` 呼叫 `git check-ignore`；④ `classifier.py` 補齊 `frozenset` 精確字面值、預帶斜線 `startswith(tuple)` 與 `*.ext`/`**/*.ext` C 級 `endswith(tuple)` 快路徑（消除預設排除清單正則回溯），同步修正帶萬用字元 `prefix/**` 與 `**/seg/**` 後備分支；⑤ 提升 `BaselineUnion` 分類器與 `_hoist_workspace_roots` 避免重複編譯與重複解析，`watcher.py` 先判 O(1) 條件再走父鏈查詢。
  - **BUG 與潔淨度修復**：① `_scan_remote_subtree` 偵測 Drive 同父夾下「同名目錄＋同名一般檔」碰撞（含單路徑祖先碰撞），標記 `REMOTE_DUPLICATE` 並透過 `duplicate_dir_prefixes` 阻斷子孫避免 `IsADirectoryError` 崩潰；② 補齊 `reconciler.py` 遺漏之 `StatusInput` 匯入（`F821`）；③ `module_entry.py::clean` 補齊 `enforce_rebind_fence` 與未初始化 Shared Drive `drive_id` 解析，`compute_status(remote=True)` 同步補齊 `drive_id` 解析；④ `remote_state.py` 修復僅含重複狀態檔（`mutations=[]`、`prune_live_slugs=None`）時略過合併隔離與並發覆寫 `all_present` 假真漏洞，修正文件字串、`Literal` 型別與避免雙重序列化；⑤ `watch on` 與成功 `init` 清除 `_watch_auth_paused` 鎖存、修正 Rule 3 功能分支墓碑刪除 `--dry-run` 多計數、`config.project.json.tmpl` 補齊 `repo_dir`/`default_branch`、`list_revisions` 補取消點、`quarantine.py` 補 `Iterator[bytes]` 型別、`git_probe.py` 舊版 Git `<2.25` 後備補齊 `YscbError` 攔截與輸出上限。
- **量測數據（多輪中位數＋`item_count=611`）**：
  - 實機全倉 `sync --dry-run --profile`：**`6,617.59 ms`**（累計自 Step 0 `60,738ms` 降 **-89.1%，9.2× 加速**；`Task Self` `2.63ms`；`remote_folders.cache` 預熱後由單元測試驗證 1 批扁平預取）。
  - 實機單路徑 `sync docs/README.md --dry-run --profile`：**`2,103.54 ms`**（累計自 Step 0 `60,150ms` 降 **-96.5%，28.6× 加速**）。
  - 實機離線 `status --profile`：總耗時 **`149.10 ms`**，Daemon Task **`77.56 ms`**（累計自 Step 0 `209.37ms` 降 **-63.0%**；`Classify` **`4.95 -> 2.52ms` (-49.1%，累計 -94.6%)**；`Task Self` **`1.95ms` (-97.7%)**）；剖面樹 100% 單根無重複 `Gdws/` 前綴。
  - 合成基準（`items=611, dirs=80`）：`status_offline` **`47.12 -> 45.88ms` (累計 -56.7%)**；`full_dry_run` **`58.19 -> 53.56ms` (累計 -62.0%)**；`single_path_dry_run` **`49.86 -> 47.10ms` (累計 -67.0%, `net_calls` 95 -> 5)**。
- **回歸驗證**：`dev check gdrive-workspace --strict` PASS（19 files, 0 fails/warns）；`dev test gdrive-workspace --all-scopes -j 2` PASS（**25/25**, +2 組新回歸測試，0 刪除斷言，0 ResourceWarning）；`@build` 熱部署與實機 `--profile` 通過。
- **裁決理由**：**KEEP** — 完成第 3/3 優化波次，累計達成全倉 9.2×／單路徑 28.6×／離線核心 -63.0% 加速、單根全覆蓋 Profiling 埋點，並收斂全部實證 P0/P1 缺陷（commit `f6ddf074`）。

---

## 3. 停機原因與收官宣告 (Stop Reason & Loop Closure)

- **停機原因**：**已達契約核定優化波次上限（`3/3` Optimization Waves 完成；連同不計上限之 Wave 1 埋點＋體感波共 4 個 `KEEP` 波次）**。
- **執行總結**：
  - 全程 4 波（W1 埋點＋體感、W2~W4 三輪 `no-ast-kdb` 盲眼探索＋盲眼反方 `Devil's Advocate` 驗證）皆達 `KEEP`（0 `REVERT`），累計產出 4 個原子優化 Commit。
  - 回歸測試自 16 組強化至 **25/25 全綠**（`tests-strengthen-only`，0 刪除或放寬既有斷言）；`dev check gdrive-workspace --strict` 0 fails / 0 warns；Exit B 共登記 5 項（`DA-01`~`DA-05`）於 [deferred_audit.md](./deferred_audit.md) 待 `code.perf-review` 裁決。
  - 準備推進前沿至 `code.perf-review` 進行總驗收與簽核呈遞。
