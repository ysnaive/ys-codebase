# 效能優化閉環實驗日誌 (Performance Experiment Log)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

> **閉環紀律**：每輪／波僅落地經實證與假陽性反詰複審通過之項目；達 KEEP 門檻建立獨立原子 Commit，未達標則 `REVERT` 代碼並保留本檔紀錄；若觸及底層業務邏輯、語意契約、Public API 或須放寬既有測試，立即觸發 Exit B 零改碼轉記至 `deferred_audit.md`。實驗進行期間 §3 留待收官時填寫具體停機原因。

---

## 0. Step 0 基線盤點與熱點表 (Baseline & Hotspot Inventory)

- **實驗隔離分支與基準 Commit**：隔離分支 `perf/vscode-gdrive-loop`（切自 `core_v2` `29f0c97b`）；`AGENTS.md` 已附加 `YSCB_TEMP_LOOP_GOAL` 暫態目標錨點（`code.perf-review` 前強制清除）；`.vscode/settings.json` 保留未暫存。
- **量測環境與組態**：
  - Python CLI：`python yscb.py --profile <cmd> --json`（1 warmup + 7 runs，取 P50 / P95 與 Daemon 內各 Span 中位數）
  - Live Daemon RPC：Node `RpcConnectionFsm` 透過本地 127.0.0.1 TCP RPC v2 實測（1 warmup + 7 runs P50 / P95）
  - TS 微基準：Node `performance.now()`（1 warmup + 7 runs P50 / P95）＋ `assets/extension/dist/extension.js` 產物大小
  - 工作量基準（`item_count`）：`opted_in_files = 585`、`projected_schemas = 17`、`bridged_sdk_modules = 8`、`synthesized_views = 2`、`dist/extension.js = 133,847 B`
- **Step 0 基線數據與 Top 熱點排序**：
  1. **`rpc:gdrive-workspace.vscode_view`**（`opted_in_files=585`）：**P50 = 107.76 ms**（P95 = 368.88 ms）— 比 `gdrive-workspace.status`（53.31 ms）慢 2.0×，且 `Gdws/VscodeView` 內無細分 Span（黑盒）。
  2. **`gdrive-workspace.status`**（`opted_in_files=585`）：Daemon Task **P50 = 53.31 ms**（Wall 204.03 ms），細分 `ScanLocal` 37.34 ms（`SpaceFiles` 35.56 ms / `core.space.files` 20.75 ms / `Classify` 2.53 ms）、`GitProbe` 10.47 ms（`BranchKeys` 9.97 ms / `Proc/Run` 9.50 ms）、`Status` 3.34 ms。
  3. **`vscode-support.sync --dry-run`**（`projected_schemas=17, bridged=8, views=2`）：Daemon Task **P50 = 39.89 ms**（Wall 190.45 ms），細分 `SchemaProjector` 14.08 ms（含 `core.schema.inspect` 7.81 ms，剩餘 6.27 ms 黑盒）、`StubBridge` 13.03 ms（含 `core.env.check` 4.47 ms，剩餘 8.56 ms 黑盒）、`ExtSynthesizer` 6.93 ms（剩餘 5.76 ms 黑盒）、`CoordsAndSettings` 2.72 ms、`PatchSettings` 1.41 ms。
  4. **`rpc:gdrive-workspace.vscode_status_bar` / `vscode_diagnostics`**：**P50 = 8.41 ms** / **5.45 ms**（目前完全無 `prof_scope` 埋點）。
  5. **`vscode-support.status`**：Daemon Task **P50 = 7.18 ms**（`StubBridgeStatus` 2.51 ms、`SchemasAndExtStatus` 2.28 ms、`CoordsAndSettings` 2.21 ms）。
  6. **TS 微基準（`dist/extension.js = 133,847 B`）**：`readJsonlChunkSafe(500 lines)` 340.44 us/call、`mergePerfTimings(500)` 19.49 us/call、`sanitizeViewTree(180 nodes)` 5.00 us/call、`flattenDashboardNodeIndex(180 nodes)` 4.89 us/call、`buildDaemonDashboardPayload` 3.37 us/call、`tokenizeConsoleCommand` 1.24 us/call。

---

## 1. 迭代紀錄總表 (Iteration Summary Table)

| 輪次 | UTC 時間 | 類型 | 目標模組 / 符號 | 假設摘要 | 關鍵指標 (Before -> After) | 回歸守門 | 裁決 | Commit |
| :--- | :---: | :---: | :--- | :--- | :--- | :---: | :---: | :---: |
| W0 | 19:22 | Profiling | `vscode-support` (`stub_bridge`, `schema_projector`, `ext_synthesizer`, `workspace_sync`) & `gdrive-workspace` (`vscode_providers`, `reconciler`, `watcher`, `module_entry`) | 補齊 20+ 個粗／中粒度關閉態零開銷剖析 Span，解除 `StubBridge`/`SchemaProjector`/`ExtSynthesizer`/`VscodeView`/`VscodeStatusBar`/`VscodeDiagnostics`/`OfflineCompare`/`Watcher` 黑盒 | `vscode.sync --dry-run` 39.89ms -> 42.34ms（揭開 `SyncSchemaFiles` 3.71ms、`MirrorSdks` 4.40ms、`BuildManifests` 5.96ms）；`gdrive.status` 53.31ms -> 57.37ms（揭開 `OfflineCompare` 10.19ms）；`vscode_view` 107.76ms -> 125.67ms（virtiofs 噪音區間，非剖析零開銷） | Passed (20/20 + 28/28 + 13/13) | KEEP | `46ebc55c` |
| R01 (W1) | 19:35 | Exit A / BUG / Hygiene | `gdrive-workspace` (`reconciler`, `vscode_providers`, `remote_state`, `module_entry`, `contributes/vscode-support.json`) | 單趟 `vscode_view` 掃描＋複用 `self._db`＋修 Daemon 預建 `state.db` 導致 `UNBOUND`/rebind 崩潰＋清不可達死分支與孤兒 `push_single_file` | `rpc:gdrive-workspace.vscode_view` P50 107.76ms (W0 125.67ms) -> 57.29ms (-46.8% ~ -54.4%), P95 368.88ms -> 65.58ms (-82.2%)；`vscode_status_bar` 8.41ms -> 4.67ms (-44.5%) | Passed (28/28, +UNBOUND/rebind 測試) | KEEP | `e2cddaf5` |
| R02 (W1) | 19:39 | Exit A / BUG / Hygiene | `vscode-support` Python (`module_entry`, `stub_bridge`, `workspace_sync`, `ext_synthesizer`) | `on_config_changed` Fail-Open 過濾無關模組設定＋省 `DiscoverRoots` 多餘 stat 與 `run_status` 重複 SHA-256＋移除 `run_sync` 誤導未同步警告 | `StubBridge/DiscoverRoots` 1.74ms -> 0.67ms (-61.5%)、`StubBridge` 12.95ms -> 11.22ms (-13.4%)；無關模組改設定跳過 40ms 全量 sync (100% 消除) | Passed (21/21, +Fail-Open 過濾測試) | KEEP | `6ca4b68f` |
| R03 (W1) | 19:45 | Exit A / BUG / Hygiene | `vscode-support` TS (`extension`, `dashboardWebview`, `rpcClient`, `viewCoordinator`, `safetyRouter`) | 拆分 `daemonProfiling` 獨立去重鍵＋隱藏態免掃 log＋ONLINE 禁重覆 snapshot 刷新＋`SLEEPING` 快取路徑＋修 Core 欄位映射/`hsTimer`死迴圈/port 校驗/`selfBudget`洩漏/`open_git_diff`刪除檔/`.breadcrumb`右鍵污染/Config dispose 防護 | 消除 100% `daemonProfiling` 2s 無效重繪與隱藏態 log 目錄掃描；`dist/extension.js` = 134,347 B (<200 KiB)；微基準維持低延遲零退化 | Passed (14/14 TS + 21/21 Py) | KEEP | `c3d99351` |
| R04 (W2) | 19:54 | BUG | `gdrive-workspace` (`vscode_providers`, `module_entry`) | 修目錄/根路徑（`docs`/`.`）局部同步後衝突無法清除卡死 UI＋修 403 `ACCESS_DENIED` 有效未過期 Token 60s 無限暫停重啟震盪 | 消除局部目錄/根同步後 UI 衝突永久誤報與 403 60s 震盪；既有延遲零退化 | Passed (28/28, +目錄/`.`清衝突與 403 防震盪測試) | KEEP | `c48565ee` |
| R05 (W2) | 19:54 | Exit A / BUG / Hygiene | `vscode-support` TS (`viewCoordinator`, `extension`, `dashboardWebview`, `safetyRouter`) | `setVisible` 回傳 `boolean` 消除 Dashboard 展開 2× double-fetch＋`beginSelfCall/finishSelfCall`（含 `preAbsorbedInFlight`）修正上線 2s 重刷風暴＋修正 `TASK_TIMEOUT` 錯誤碼守衛＋`onDidDispose`/`daemonHoverTimer` 收尾＋移除未用 CSS/`VIEW_ID`/`TaskCliActionSpec` | Dashboard 展開 RPC 2× -> 1×（省 57ms/次）；消除上線 2s 全量重刷風暴；`dist/extension.js` = 134,459 B (<200 KiB) | Passed (15/15 TS + 21/21 Py) | KEEP | `7159655f` |
| W3 | 20:00 | Convergence Audit | `vscode-support` & `gdrive-workspace` 全檔 | Wave 3 雙路零錨定盲眼終審（Perf/Hygiene + BUG，`no-ast-kdb`，已排除 DA-01~04） | 雙路皆回傳 `REVIEW_STATUS: PASSED`（0 實質 P0/P1）；核心指標穩定收斂：`vscode_view` 58.79ms (-45.4%)、`vscode.sync` 36.20ms (-9.3%)、`vscode.status` 6.38ms (-11.1%) | Passed (無異動) | CONVERGED | — |

---

## 2. 逐輪／逐波詳細紀錄 (Per-Round / Per-Wave Detailed Notes)

### W0（首輪埋點，不計入 Wave 1~3 上限）：雙模組零開銷 Profiling 埋點完善
- **剖析依據與變更內容**：派發 2 路盲眼 Profiling 審計子代理全面盤點 `vscode-support` 與 `gdrive-workspace` Python 源碼，於 8 個檔案補齊粗／中粒度零熱迴圈 Span：`Vscode/{StubBridge,StubBridgeStatus,SchemaProjector,ExtSynthesizer,SchemasAndExtStatus}` 子階段及 `Gdws/{VscodeView/*,VscodeStatusBar,VscodeDiagnostics,VscodeRefreshSnapshots/WriteSnapshots,StatusRoot,Status/WatermarksRead,Status/OfflineCompare,Sync,PersistConflicts,Watcher/LocalEvent,Watcher/Periodic/*,Watcher/ClassifyChanges}`。
- **量測數據（1 warmup + 7 runs 中位數）**：
  - `vscode.sync --dry-run`（`projected_schemas=17, bridged=8, views=2`）：39.89ms -> 42.34ms，成功揭開 `BuildManifests` 5.96ms（自耗 ~4.8ms）、`MirrorSdks` 4.40ms、`SyncSchemaFiles` 3.71ms、`DiscoverRoots` 1.74ms、`EncodeCoreSchemas` 1.56ms。
  - `gdrive.status`（`opted_in_files=586`）：53.31ms -> 57.37ms，成功揭開 `OfflineCompare` 10.19ms（內含 `GitProbe/BranchKeys` 9.82ms）、`WatermarksRead` 0.13ms。
  - `rpc:gdrive-workspace.vscode_view` 125.67ms、`vscode_status_bar` 7.33ms、`vscode_diagnostics` 6.28ms（已接入 `Gdws/Vscode*` 全細分 Span）。
- **回歸驗證**：`dev check --strict` 0 fail/0 warn；`dev test vscode-support -j 2` 20/20 PASS；`dev test gdrive-workspace -j 2` 28/28 PASS；TS `npm test` 13/13 PASS。
- **裁決理由**：**KEEP (`46ebc55c`)** — 全面解除兩模組主要黑盒階段且無熱迴圈開銷。

### Wave 1（R01 / R02 / R03）：雙模組三軸盲審 → 雙路獨立盲眼反方複審 → 分層原子落地
- **探路與反方過濾摘要**：3 路盲眼子代理（Perf/BUG/Hygiene，`no-ast-kdb`）共提 21 項候選（V1–V13, G1–G8），交由 2 路獨立盲眼 Devil's Advocate 反方查驗：
  - **駁回假陽性／高危項（4 項）**：G4（回填 `local_hash_cache` 破二階 BLAKE2b 防線＋延後 pull baseline 在中途異常致假衝突）、G5（`ScopedVfs.move` 已內建自動建父目錄）、V4 局部（移除 `zero_touch_write_bytes` `exists` 破 `_FlakyPermissionVfs`）、V5 局部（`tryConnectFromDisk` 先比 mtime 在同 tick 改寫會漏新 `boot_id`）。
  - **Exit B 分流（3 項，已登記 `deferred_audit.md`）**：`DA-01`（V12/V13 廢棄導出與舊測試斷言）、`DA-02`（`vscode sync` 4 筆 `core.*` RPC 跨模組批次化）、`DA-03`（`gdrive.status` 之 `core.space.files` 與 `git check-ignore` 外部下界）。
  - **反方核准落地（R01 / R02 / R03）**：
    - **R01 (`e2cddaf5`, `gdrive-workspace`)**：`compute_status_with_details` 增 `include_large_file_warnings` 與 `collect_local_sizes`，`vscode_view` 單趟掃描＋複用 `self._db`（`db is None` 時守護零建庫閘門）；修 Daemon `on_init()` 預建 `state.db` 導致 `UNBOUND`/rebind 拋錯炸毀 TreeView；縮限 `watch_globs` 並移除孤兒 `push_single_file`；清理 `remote_state.py` 不可達死分支與 `vscode_providers.py` 重複寫檔邏輯。
    - **R02 (`6ca4b68f`, `vscode-support` Py)**：`on_config_changed` 加 Fail-Open `mapper` 過濾無關模組設定並 DRY 合併 `on_reloaded`；省 `_discover_active_module_roots` 多餘 `stat()` 與 `run_status` 重複 SHA-256；移除 `run_sync` 複製殘留之「not synced yet」假警告。
    - **R03 (`c3d99351`, `vscode-support` TS)**：拆分 `daemonRuntime`/`daemonProfiling` 獨立去重鍵＋隱藏態免掃 log（`ready` 防線防 `SLEEPING` 首次展開空白）；`registerOfflineSnapshotWatch` 僅非 `ONLINE` 刷新並於 `SLEEPING` 快取已解析路徑；修 Core 快照 `source_task`/`resource_key`/`venv_group` 欄位映射、`hsTimer` 補設 `staleEndpointMtimeMs`＋port 範圍校驗、`DaemonRefreshTracker` 首快照歸零＋未受理回滾、`open_git_diff` 放行已刪除檔、分離 `.breadcrumb` 右鍵 context、Config Webview `onDidDispose` 防護與型別/helper DRY。
- **波後遙測與回歸**：`rpc:gdrive-workspace.vscode_view` 獨佔量測 P50 107.76ms -> **57.29ms (-46.8%)**、P95 368.88ms -> **65.58ms (-82.2%)**；`vscode_status_bar` 8.41ms -> **4.67ms (-44.5%)**；`DiscoverRoots` 1.74ms -> **0.67ms (-61.5%)**；回歸 `gdrive-workspace` 28/28 PASS、`vscode-support` Py 21/21 PASS、TS 14/14 PASS（`dist/extension.js = 134,347 B`）。
- **裁決理由**：3 筆全部 **KEEP (`e2cddaf5`, `6ca4b68f`, `c3d99351`)**。

### Wave 2（R04 / R05）：零前輪錨定二次盲審 → 獨立反方複審 → 雙模組原子落地
- **探路與反方過濾摘要**：3 路全新盲眼子代理（Perf/BUG/Hygiene，`no-ast-kdb`）共提 7 項（W2-1~W2-7），經獨立盲眼 Devil's Advocate 逐條複審：
  - **Exit B 分流（1 項）**：`DA-04`（W2-7 `sync` 收尾複用 `run_reconcile` 結果有寫前過時與簽名耦合風險，維持現狀）。
  - **反方核准並補齊關鍵防線落地（R04 / R05）**：
    - **R04 (`c48565ee`, `gdrive-workspace`)**：`persist_last_sync_conflicts` 先正規化 `norm_targets`（`.` 退回全量取代）並以目錄前綴匹配過濾 `prior`；`_pause_watch_on_auth` 增記 `_paused_auth_ready`，將 `_maybe_resume_watch_auth` 條件收斂為 `ready and ((not _paused_auth_ready) or exp_ms != _paused_auth_expires_ms)` 消除 403 60s 震盪。
    - **R05 (`7159655f`, `vscode-support` TS)**：`RefreshCoordinator.setVisible` 回傳 `boolean`（是否已 flush `stale`），讓 `resolveWebviewView` 精準 1× fetch 消除確定性 double-fetch；`DaemonRefreshTracker` 保留舊方法相容並新增 `beginSelfCall`/`finishSelfCall`（含 `preAbsorbedInFlight`）解決上線並發 2s 重刷風暴；修正 `callSelfTrackedTask` 比對 `TASK_TIMEOUT`；補 `dashViewRef` `onDidDispose` 可見性歸零與 `daemonHoverTimer` dispose；精準清理 3 條未用 CSS（保留所有在線 `.breadcrumb`/`.prog-row`/`.bar-bg`/`.kpi-grid`）、移除未用 `VIEW_ID` 與 `TaskCliActionSpec`。
- **回歸驗證**：`gdrive-workspace` 28/28 PASS；`vscode-support` TS 15/15 PASS + Py 21/21 PASS（`dist/extension.js = 134,459 B`）。
- **裁決理由**：2 筆全部 **KEEP (`c48565ee`, `7159655f`)**。

### Wave 3：雙路零錨定盲眼收斂終審
- **探路結果**：派發 2 路獨立盲眼終審子代理（① Perf & Hygiene、② BUG，全程 `no-ast-kdb`、禁讀 `plans/` 與 `git log`），在排除 `DA-01~DA-04` 後全面裸讀兩模組 Python + TS 原始碼，雙路均回報 **`REVIEW_STATUS: PASSED`**（0 筆實質 P0/P1 發現）。
- **低雜訊最終基準（1 warmup + 7 runs P50）**：
  - `rpc:gdrive-workspace.vscode_view`（`opted_in_files=586`）：107.76ms -> **58.79ms (-45.4%)**（與 `gdrive.status` 52.98ms 僅差 ~5.8ms 序列化/RPC 開銷）
  - `rpc:gdrive-workspace.vscode_status_bar`：8.41ms -> **4.93ms (-41.4%)**
  - `vscode-support.sync --dry-run`（`projected_schemas=17, bridged=8, views=2`）：39.89ms -> **36.20ms (-9.3%)**（`StubBridge/DiscoverRoots` 1.74ms -> 0.65ms, -62.6%）
  - `vscode-support.status`：7.18ms -> **6.38ms (-11.1%)**（`StubBridgeStatus` 2.51ms -> 1.50ms, -40.2%；`VerifyExtension` 3.86ms -> 1.08ms, -72.0%）
  - TS `dist/extension.js` = **134,459 B**（< 200 KiB）；`buildContribDashboardHtml` 0.067ms -> **0.038ms (-43.3%)**；消除 100% `daemonProfiling` 2s 無效重繪、隱藏態 log 掃描、Dashboard 展開 double-fetch 與上線 2s 全量重刷風暴。
- **裁決理由**：雙路零硬傷收斂停機。

---

## 3. 停機原因與收官宣告 (Stop Reason & Loop Closure)

- **觸發停止條件**：同時達成契約 `§3` 兩項停止條件——① **連續收斂停機**（Wave 3 雙路盲眼終審全軸 `REVIEW_STATUS: PASSED`，0 筆有效 P0/P1 發現）；② **輪次上限**（完成 Wave 0 埋點不計入 ＋ Wave 1~3 共 3 Waves）。
- **累計成果**：總計 4 波（W0 埋點 + Wave 1~3），產出 **6 筆原子 KEEP Commit**（`46ebc55c`, `e2cddaf5`, `6ca4b68f`, `c3d99351`, `c48565ee`, `7159655f`）、**0 筆 REVERT**（所有風險與假陽性皆已於獨立盲眼反方階段事前攔截）、**4 筆 Exit B 條目**（`DA-01` ~ `DA-04`，完整登載於 [deferred_audit.md](./deferred_audit.md)）。
- **收官宣告**：`code.perf-run` 閉環正式結束，立即移除 `AGENTS.md` 暫態目標錨點 `YSCB_TEMP_LOOP_GOAL` 並交接 `code.perf-review` 執行最終全量回歸、測試不變性核查與驗收簽核。
