# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：
  1. 完成 `vscode-support` 與 `gdrive-workspace` 4 波次（Wave 0 埋點＋Wave 1~3）不變性效能優化閉環（6 筆原子 KEEP Commit，0 REVERT，Wave 3 雙路盲眼終審皆回報 `REVIEW_STATUS: PASSED`）：新增 20+ 個零開銷剖析 Span、單趟 `vscode_view` 掃描與 `self._db` 複用、拆分 `daemonProfiling` 獨立去重與隱藏態免掃 log、消除 Dashboard 展開雙重拉取與上線 2s 全量重刷風暴、加上 `on_config_changed` Fail-Open 過濾，並修復 9 項實質 BUG。
  2. 完成 Exit B 收尾項目落地（`REV-01` + `REV-02`）：清理 `vscode-support/extension_src/` 廢棄導出／欄位與過時舊測（DA-01，-410/+81）、實作 `core` 同行程 Tier 0 `core.space.files` 免重複 `DataclassCodec` 編解碼直通路徑（DA-03）、Core 排除 `--supervisor`/`--console` 常駐伺服進程寫入 `perf/*.jsonl`、`mergePerfTimings` 過濾歷史常駐記錄並按 `task_id` 聚合平均耗時、`Diagnostics & Locks` 改為常駐 foldout 與 `.row` + 狀態色 SVG icon、確認並清理 `.vscode/settings.json` 過時 `core_v2/_meta` 鍵，以及入庫零業務耦合 SDUI 長期路線圖提案。
- **關鍵設計取捨**：
  - `core.space.files` 同行程直通路徑嚴格限定「同工作區本地 Tier 0 + `output_type == tuple[SpaceFileEntry, ...]` + 實測元素全為 `SpaceFileEntry`」，完整保留 `QuiesceWait`、`Stage1Gates`、`Task` 剖析與權限過濾；跨倉／Tier 1／CLI 維持 JSON 編碼。
  - 拒絕破壞二階 BLAKE2b 防線的 `local_hash_cache` 假寫入與會導致快照過時的 `run_reconcile` 耦合（DA-04 Drop）；架構層 UI 零業務耦合願景移入長期路線圖追蹤。
- **驗證成果摘要**：
  - 最終全量回歸：`dev check --all --strict` **10/10 PASS**、`dev test core -j 2` **113/113 PASS**、`dev test vscode-support -j 2` **21/21 PASS**、`dev test gdrive-workspace -j 2` **28/28 PASS**、TS `npm run typecheck && npm run build && npm test` **16/16 PASS**（`dist/extension.js = 135,226 B < 200 KiB`）、`kdb docs check --strict` **48 篇 0 errors / 0 warns**、`vscode sync` `settings_updated=False, extension_synced=True`。
  - 量化加速（1 warmup + 7 runs P50，`opted_in_files=588`）：`SpaceFiles` 31.14ms -> **16.02ms (-48.6%)**（編解碼外殼 12.62ms -> **1.00ms, -92.1%**）；`gdrive-workspace.status` 53.31ms -> **38.41ms (-28.0%)**；`rpc:gdrive-workspace.vscode_view` 107.76ms -> **48.13ms (-55.3%，2.24× 加速)**；`vscode.sync --dry-run` 39.89ms -> **36.20ms (-9.3%)**；`vscode.status` 7.18ms -> **6.38ms (-11.1%)**。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `.vscode/settings.json` | Modify | 確認 v1->v2 託管鍵無誤，移除過時 `python-envs.pythonProjects`（`core_v2/_meta`） |
| `docs/core/execution.md` | Modify | 補述同行程 Tier 0 `core.space.files` 免重複編解碼直通邊界 |
| `docs/vscode-support/design.md` | Modify | 對齊 `on_config_changed` Fail-Open 過濾、`mergePerfTimings` 聚合過濾、常駐 `Diagnostics & Locks` 與 `RefreshCoordinator`/`DaemonRefreshTracker` 契約 |
| `plans/roadmap/vscode_support_zero_coupling_sdui_and_state_machine.md` | New | 入庫 `vscode-support` 完整狀態機、事件驅動與零業務耦合 Composable SDUI 長期路線圖提案 |
| `yscb/source/core/core/execution/runtime/contracts.py` | Modify | `execute_encoded_with_presentation` 支援同行程 `tuple[SpaceFileEntry, ...]` typed fast-path |
| `yscb/source/core/core/execution/runtime/dispatcher.py` | Modify | `_NestedInvokeSpec` 與 `_build_tier0_callbacks` 透傳同工作區 typed fast-path |
| `yscb/source/core/core/execution/runtime/module_slot.py` | Modify | `StepContextCallbacks`/`LocalStepExecutionSpec` 與 `_StepTaskContext.call` 承接同行程 `core.space.files` 直通 |
| `yscb/source/core/core/execution/runtime/step_host.py` | Modify | `StepExecutionEnv` 與 `_run_tier0_step` 透傳 `expected_typed_output`/`typed_output_sink` |
| `yscb/source/core/core/surface/bootstrap/system_module.py` | Modify | `_PrivilegedTask.execute_encoded_with_presentation` 透傳 typed fast-path 參數 |
| `yscb/source/core/core/surface/cli/entrypoint.py` | Modify | 跳過常駐伺服進程 `core.daemon.start --supervisor/--console` 寫入 `perf/*.jsonl` |
| `yscb/source/core/tests/test_surface_sdk.py` | Modify | 補測同行程 `ctx.spaces.list_files` 命中 typed fast-path（`DataclassCodec.encode_typed` 0 次呼叫） |
| `yscb/source/gdrive-workspace/contributes/vscode-support.json` | Modify | 移除孤兒 `push_single_file` 動作與重複 snapshot glob，縮限 `config.project.json` 監聽 |
| `yscb/source/gdrive-workspace/gdrive_workspace/reconciler.py` | Modify | 補 `WatermarksRead`/`OfflineCompare` 埋點；`compute_status_with_details` 支援 `include_large_file_warnings` 與 `collect_local_sizes` |
| `yscb/source/gdrive-workspace/gdrive_workspace/remote_state.py` | Modify | 刪除 `all_present` 內不可達 `if dup_entries:` 死分支（保留 `and not dup_entries` 防併發守門） |
| `yscb/source/gdrive-workspace/gdrive_workspace/vscode_providers.py` | Modify | 單趟掃描＋可選 `db` 複用＋`UNBOUND`/rebind 降級＋目錄/`.`前綴清衝突＋完整 `Gdws/Vscode*` 埋點 |
| `yscb/source/gdrive-workspace/gdrive_workspace/watcher.py` | Modify | 補 `Gdws/Watcher/ClassifyChanges` 零開銷埋點 |
| `yscb/source/gdrive-workspace/module_entry.py` | Modify | 補 `Gdws/{Sync,StatusRoot,Watcher/*}` 埋點、透傳 `db` 至快照／view、修 403 Watch 60s 震盪 |
| `yscb/source/gdrive-workspace/tests/test_watcher_and_cli.py` | Modify | 補測預建 `state.db` `UNBOUND`/rebind 降級、目錄/`.`清衝突與 403 防震盪 |
| `yscb/source/vscode-support/assets/extension/bundle_manifest.json` | Modify | 同步編譯產物與源碼樹 SHA-256 清單 |
| `yscb/source/vscode-support/assets/extension/dist/extension.js` | Modify | 重建精簡單檔擴充產物（`135,226 B < 200 KiB`） |
| `yscb/source/vscode-support/extension_src/src/dashboardWebview.ts` | Modify | 修正 Core 快照欄位映射、移除廢棄欄位／死 CSS／無用變數、常駐 `Diagnostics & Locks`（`.row` + SVG icon）、分離 `.breadcrumb` context |
| `yscb/source/vscode-support/extension_src/src/extension.ts` | Modify | 拆獨立去重鍵＋隱藏態免掃 log、消 Dashboard 展開 double-fetch、上線並發追蹤與 `TASK_TIMEOUT` 守衛、ONLINE 禁重覆 snapshot 刷新、`open_git_diff` 放行刪除檔、Config/Dashboard dispose 收尾 |
| `yscb/source/vscode-support/extension_src/src/offlineStore.ts` | Modify | 移除廢棄 `readRecentPerfLogs`、`mergePerfTimings` 過濾常駐伺服記錄並按 `task_id` 聚合平均耗時 |
| `yscb/source/vscode-support/extension_src/src/rpcClient.ts` | Modify | `hsTimer` 補設 `staleEndpointMtimeMs` 防死迴圈、校驗 `1 <= port <= 65535` |
| `yscb/source/vscode-support/extension_src/src/safetyRouter.ts` | Modify | 移除冗餘 `TaskCliActionSpec` 與未用 `_allowNonExistent` 參數 |
| `yscb/source/vscode-support/extension_src/src/viewCoordinator.ts` | Modify | 移除廢棄 `buildDaemonRuntimeNodes` 等；`setVisible` 回 `boolean`；`DaemonRefreshTracker` 增 `beginSelfCall`/`finishSelfCall` |
| `yscb/source/vscode-support/extension_src/test/extension.test.mjs` | Modify | 遷移舊測並新增 Wave 1 / Wave 2 / REV-02 防回歸案例（16/16 PASS） |
| `yscb/source/vscode-support/module_entry.py` | Modify | `on_config_changed` 加 Fail-Open 過濾並 DRY 合併 `on_reloaded` |
| `yscb/source/vscode-support/tests/test_ext_synthesizer.py` | Modify | 補測 `on_config_changed` Fail-Open 過濾正負案例與首次 sync 無誤導警告 |
| `yscb/source/vscode-support/vscode_support/ext_synthesizer.py` | Modify | 補 `ReadModuleAssets`/`BuildManifests`/`WriteExtensionFiles` 零開銷埋點 |
| `yscb/source/vscode-support/vscode_support/schema_projector.py` | Modify | 補 `EncodeCoreSchemas`/`LoadCustomSchemas`/`SyncSchemaFiles` 零開銷埋點 |
| `yscb/source/vscode-support/vscode_support/stub_bridge.py` | Modify | 補 `DiscoverRoots`/`MirrorSdks`/`ConflictCheck`/`ExtraPaths` 埋點並省多餘 `stat()` |
| `yscb/source/vscode-support/vscode_support/workspace_sync.py` | Modify | 拆 `ScanSchemas`/`VerifyExtension` 埋點、省重複 SHA-256、移除 `run_sync` 殘留未同步假警告 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/core/execution.md`、`docs/vscode-support/design.md` | 已更新 | 已實讀受波及手冊（含 `docs/vscode-support/spec.md`、`docs/gdrive-workspace/spec.md` 等），同步最新執行契約並通過 `kdb docs check --strict`（48 篇 0 errors / 0 warns） |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/core/DESIGN_NOTES.md`、`docs/vscode-support/DESIGN_NOTES.md` | 免更 | 本次無新增反直覺架構妥協，遵守防膨脹公理 |
| **微觀 (Docstrings)** | `core`、`vscode-support`、`gdrive-workspace` 變更檔案 | 已更新 | 公開／內部介面 Docstrings 準確無誤，diff 掃描確認生產碼零工單編號註解 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX`/`REV-XX`/`DA-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
perf(vscode-support,gdrive-workspace,core): complete perf-loop optimization, DA-01/DA-03 cleanup, and Profiling UI fixes
```
