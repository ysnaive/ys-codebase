# 特別授權高頻迭代紀錄書 (Iterate Revision Log)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 0. 特別授權聲明 (Special Authorization Scope)

本文件受開發者顯式授權啟動 `code.iterate` 高頻短循環源碼開發流程：
- **豁免範圍**：豁免 `code.p01`~`code.p05` 重型前置規格書撰寫與 `aw.revision` 百行（`<= 100 LOC`）修訂上限。
- **強制底線**：全程維持「零臆測（Zero Speculation）」、「零敷衍修補（Zero Shallow Patches）」、第一方架構邊界隔離與實機回歸測試紀律；高頻迭代結束後直通 `code.p06`（全量 `REV-XX` 追溯測試與開發者簽核）及 `code.p07`（雙層文檔對齊結案）。
- **授權範圍與目標**：落地 Exit B 拍板收尾項 **DA-01**（清理 `vscode-support/extension_src/` 4 組廢棄導出／欄位與過時舊測）與 **DA-03 子項 A**（`core` 同行程 `core.space.files` 免重複 `DataclassCodec` 編解碼），並檢查根目錄 `.vscode/settings.json` v1 -> v2 遷移完整性；本輪暫不合併 `perf/vscode-gdrive-loop` 分支與結案歸檔，靜待開發者確認實測結果與 `.vscode/settings.json` 處置。

---

## 1. 短循環迭代紀錄 (Short-Cycle Iterations)

### [REV-01] DA-01 (`vscode-support` 死碼與舊測清理) ＋ DA-03 (`core.space.files` 同行程零重複編解碼)
- **異動檔案**：
  - `yscb/source/vscode-support/extension_src/src/{viewCoordinator,offlineStore,dashboardWebview,safetyRouter,extension}.ts`
  - `yscb/source/vscode-support/extension_src/test/extension.test.mjs`
  - `yscb/source/vscode-support/assets/extension/{dist/extension.js,bundle_manifest.json}`
  - `yscb/source/core/core/execution/runtime/{contracts,module_slot,step_host,dispatcher}.py`
  - `yscb/source/core/core/surface/bootstrap/system_module.py`
  - `yscb/source/core/tests/test_surface_sdk.py`
- **變更摘要**：
  - **DA-01**：移除生產碼 0 呼叫之 `buildDaemonRuntimeNodes`（含 `buildUriSpacesNode`、`buildLogShortcutNodes`，-285 LOC）、`readRecentPerfLogs`（-33 LOC）、`DaemonDashboardPayload.{ttlText,ttlPercent,uptimeSub}` 與 `resolveSandboxedUri` 未用第 3 參 `_allowNonExistent`，同步將 `extension.test.mjs` 對應舊測遷移至 `buildDaemonDashboardPayload`／`PerfLogCache` 並重建 `dist/extension.js`（134,190 B < 200 KiB）與 `bundle_manifest.json`。
  - **DA-03**：於 `core.execution.runtime` 同行程 Tier 0 呼叫鏈新增 `on_invoke_task_typed`／`expected_typed_output`／`typed_output_sink` 內部直通路徑（僅在同工作區本地 Tier 0 呼叫 `core.space.files` 且 `output_type == tuple[SpaceFileEntry, ...]`、全部元素實測為 `SpaceFileEntry` 時生效；完整保留 `QuiesceWait`、`Stage1Gates`、`Task` 剖析與權限過濾；跨倉／Tier 1／CLI／外部呼叫 100% 維持 JSON 編碼），並於 `test_surface_sdk.py` 補寫 spy 防回歸測試實證 `DataclassCodec.encode_typed` 呼叫數為 0。
- **實機驗證結果**：
  - `python yscb.py dev check --all --strict`：**10/10 PASS**（0 fails, 0 warns）
  - `python yscb.py dev test core -j 2`：**113/113 PASS**（25.99s）
  - `python yscb.py dev test vscode-support -j 2`：**21/21 PASS**（5.81s）
  - `python yscb.py dev test gdrive-workspace -j 2`：**28/28 PASS**（7.15s）
  - `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm run build && npm test`：**15/15 PASS**（`dist/extension.js = 134,190 B`）
  - 熱部署 `core@build` + `vscode-support@build` 後實測（1 warmup + 7 runs P50，`opted_in_files=588`）：
    - `SpaceFiles` 總耗時：**31.14ms -> 16.02ms (-48.6%)**（Self Time 編解碼外殼 **12.62ms -> 1.00ms, -92.1%**；`core.space.files` 本體 **19.31ms -> 15.02ms, -22.2%**）
    - `gdrive-workspace.status` Task P50：**53.31ms -> 38.41ms (-28.0%)**（`ScanLocal` 37.34ms -> 20.23ms, -45.8%）
    - `rpc:gdrive-workspace.vscode_view` P50：累計由 Step 0 **107.76ms -> 48.13ms (-55.3%，2.24× 加速)**，P95 **368.88ms -> 76.16ms (-79.3%)**

### [REV-02] Daemon Profiling 實機問題修復（排除常駐進程 perf 污染、按 `task_id` 聚合、常駐 `Diagnostics & Locks`）＋ `.vscode/settings.json` 清理
- **異動檔案**：
  - `yscb/source/core/core/surface/cli/entrypoint.py`
  - `yscb/source/vscode-support/extension_src/src/{offlineStore,dashboardWebview}.ts`
  - `yscb/source/vscode-support/extension_src/test/extension.test.mjs`
  - `yscb/source/vscode-support/assets/extension/{dist/extension.js,bundle_manifest.json}`
  - `.vscode/settings.json`
- **變更摘要**：
  - `core/surface/cli/entrypoint.py`：常駐伺服進程 `core.daemon.start --supervisor/--console` 退出時跳過 `flight_router.record_perf(...)`，避免將數十分鐘 Daemon 存活時長寫入 `perf/*.jsonl` 污染效能排行。
  - `offlineStore.ts`：`mergePerfTimings` 過濾 `--supervisor`/`--console` 及歷史超長存活之 `core.daemon.start` 記錄，並將磁碟 `perf/*.jsonl` 按 `task_id` 聚合平均耗時（維持 newest-first 序並為線上 `by_task` 補齊 `source_uri`）。
  - `dashboardWebview.ts`：`Diagnostics & Locks` 改為常駐 foldout（0 筆時顯示 `0`／`All clear`），內部項目改用與其他分組一致的 `.row` + 狀態色 SVG icon（新增 `"lock"` icon）取代裸黃條。
  - `.vscode/settings.json`：確認 v1 -> v2 6 項託管鍵與 17 筆 Schema 遷移無誤，移除過時無效之 `python-envs.pythonProjects`（`core_v2/_meta`）。
- **實機驗證結果**：
  - `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm run build && npm test`：**16/16 PASS**（924.0ms，`dist/extension.js = 135,226 B`）
  - `python yscb.py dev check --all --strict`：**10/10 PASS**（0 fails, 0 warns）
  - `python yscb.py dev test core -j 2`：**113/113 PASS**（22868.5ms）
  - `python yscb.py dev test vscode-support -j 2`：**21/21 PASS**（5141.8ms）
  - `python yscb.py dev test gdrive-workspace -j 2`：**28/28 PASS**（6820.0ms）

---

## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)

> **停靠守門**：高頻迭代進行中請保持下方核取方框為未勾選 `- [ ]`，可持續於 `§1` 遞增追加 `### [REV-XX]` 紀錄；待開發者明確確認高頻迭代結束後再勾選 `- [x]`，並執行 `python yscb.py aw plan check` 推進至 `code.p06` 進行全量 `REV-XX` 追溯驗收。

- [x] 開發者確認高頻迭代結束，進入 code.p06 驗收
