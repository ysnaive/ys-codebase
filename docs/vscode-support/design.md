---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/vscode-support/vscode_support/_paths.py"
  - "yscb/source/vscode-support/vscode_support/jsonc.py"
  - "yscb/source/vscode-support/vscode_support/stub_bridge.py"
  - "yscb/source/vscode-support/vscode_support/schema_projector.py"
  - "yscb/source/vscode-support/vscode_support/ext_synthesizer.py"
  - "yscb/source/vscode-support/vscode_support/workspace_sync.py"
  - "yscb/source/vscode-support/extension_src/src"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-28"
---

# `vscode-support` 2.0 內部架構與資料流設計 (`design`)

本文件說明 `vscode-support` 2.0 Python 靜態投影半部（`L0 -> L4`）與 TypeScript 本地擴充半部的內部元件拓撲、狀態機與防禦管線。

---

## 1. Python 半部 `L0 -> L4` 單向分層

```mermaid
flowchart TD
    L4["L4 module_entry.py<br/>VscodeSupportModule (CLI / Events / dev validator)"]
    L3["L3 vscode_support/workspace_sync.py<br/>run_status / run_sync / run_revert / run_validate_contributes_and_bundle"]
    L2A["L2 vscode_support/schema_projector.py<br/>project_workspace_schemas"]
    L2B["L2 vscode_support/ext_synthesizer.py<br/>synthesize_local_extension"]
    L1A["L1 vscode_support/jsonc.py<br/>patch_jsonc_top_level"]
    L1B["L1 vscode_support/stub_bridge.py<br/>sync_pylance_stub_bridge"]
    L1C["L1 vscode_support/_paths.py<br/>純字串 POSIX 路徑與 Zero-Touch VFS"]
    L0["L0 sdk.py<br/>VscodeSupportConfig / ViewProtocol v1 / VSCODE_EXTENSION_POINTS"]

    L4 --> L3
    L3 --> L2A
    L3 --> L2B
    L3 --> L1A
    L3 --> L1B
    L2A --> L1C
    L2B --> L1C
    L1B --> L1A
    L1B --> L1C
    L2A --> L0
    L2B --> L0
    L3 --> L0
    L4 --> L0
```

- **單點並發鎖與 Fail-Open 事件過濾**：`sync`、`revert`、`on_reloaded`、`on_config_changed` 與 `on_self_removing` 共持 `@task(lock="vscode:sync", concurrency=ConcurrencyMode.SERIALIZE)`；`on_config_changed` 透過 Fail-Open `mapper` 僅在全部異動路徑明確屬於無關他模組組態檔／鍵時略過同步，其餘皆放行。
- **原子物化序**：`synthesize_local_extension` 嚴格依 `resources/yscb-activity.svg`、`resources/yscb-icon.png` → `dist/extension.js` → `yscb-workspace.json`（含 `hidden_modules`、`uri_mounts` 與由 `tasks.index.json` 補全的動作元資料）→ 確定性 `package.json`（含 `"icon": "resources/yscb-icon.png"`、視圖排序 `Daemon & Runtime` → 貢獻視圖附 `"when": "!yscb.hidden.<owner>"` 與 `type: "webview"` 條件切換 → `Daemon Profiling` → `Modules & Config` 置底、通用 `view/item/context` 與 `webview/context` 選單、`item_actions` 於 Command Palette 隱藏、`sort_keys=True`、LF）順序經 `zero_touch_write_bytes` 落盤，杜絕 VS Code 讀到缺 `main` 入口之半成品。
- **選配 `dev` 驗證器隔離**：因 `dev` 屬選配依賴，`workspace_sync.py` 定義結構相容之 `DevCheckValidatorInput`（含選配預編譯 `tasks_index` 轉發以避免重複解析）與 `DevCheckValidatorOutput` 承接 `check_validators` 契約，避免靜態耦合 `yscb.dev.sdk`。

---

## 2. TypeScript 路線 A 擴充內部管線 (`extension_src/src/`)

| 檔案 | 核心職責與不變量 |
| :--- | :--- |
| `rpcClient.ts` | `RpcConnectionFsm`（`SLEEPING` / `CONNECTING` / `ONLINE` / `STOPPING`）與單調 `connectionEpoch`；Protocol v2 4-byte Big-Endian 訊框、`stream_id=0` 控制流、`meta.req_id` 配對、奇數 `stream_id` 業務流、啟動競態 `ECONNREFUSED` 有界重試（`250/600/1200ms`）與斷線重讀 `daemon.json` |
| `offlineStore.ts` | 無狀態短句柄 `readJsonlChunkSafe`（`openSync`/`readSync`/`finally closeSync`、`offset > 0` 先於 `Buffer` 層搜 `0x0A` 防切斷 UTF-8）、`findLatestLogUri`（無句柄定位最新 `.jsonl` 並略過 symlink）、`statOfflineSnapshotKey`（離線快照 mtime 變更偵測）、`PerfLogCache` 與 `mergePerfTimings`（過濾常駐 `--supervisor`/`--console` 伺服進程並按 `task_id` 聚合磁碟平均耗時，合併在線 `profiler_summary.by_task` 與來源 URI）、離線零喚醒 Config 讀取 |
| `viewCoordinator.ts` | `RefreshCoordinator`（`350 ms` debounce、可見性閘門且 `setVisible` 回傳 `boolean` 避免展開雙重拉取、`setSuspended` 隱藏暫停、Single-Flight `dirty` 合併、`MAX_CONCURRENT_BG_VIEWS = 4`）、`DaemonRefreshTracker`（`beginSelfCall`/`finishSelfCall` 含 `preAbsorbedInFlight` 扣除並發自發 RPC 防 `tasks_handled` 自循環與上線重刷風暴）、`resolveNodeResource` / `buildNodeContextValue` / `buildWebviewContextAttrs`、`isWatchPathExcluded` 硬排除、`computeUnackedDaemonErrors` / `DaemonErrorAckState` / `formatDaemonErrorsForClipboard`、`buildDaemonStatusBarState`（含紅底錯誤膠囊與 `Copy`/`Close`/`Daemon Log` 錯誤日誌 Hover 卡）、`computeNextHiddenModules` 與深度/總節點裁剪（`12` 層 / `1000` 節點） |
| `dashboardWebview.ts` | Nonce CSP 儀表板與剖析視圖渲染器：`buildDaemonDashboardPayload`（含 `unackedErrorCount` 與 `errorEntries`） / `buildDaemonDashboardHtml`（定高 1×2 KPI、`HEALTH` 錯誤日誌懸浮／點擊卡含 `Copy`/`Close`、`IN-FLIGHT` 450ms 延遲主題 Tooltip 與標題列懸停通知）、`buildDaemonProfilingHtml`（Workers/Schedules、SVG 柱狀 `Perf Timings`、常駐 `Diagnostics & Locks` 採 `.row` 與狀態色 SVG icon、Logs/URI Spaces）、`flattenDashboardNodeIndex`（收錄 `__header__` 與 `__breadcrumb__`）與 `buildContribDashboardHtml`（通用 `ViewHeaderCard` 含 `↑` 父層麵包屑與步驟 `n / m` 不裁切優先排版、單色 Codicon SVG、1px 群組分隔線與原生 `data-vscode-context` 右鍵選單） |
| `configWebview.ts` | Nonce CSP VS Code Settings 風格雙層表單（`Project`/`Local` 分頁、關鍵字過濾、Schema 說明、布林開關、字串陣列 Chips、多行 JSON 編輯框、Dirty 感知 `Save` 與 `Reset Local`；在線 RPC / 休眠零喚醒直讀 / `--cold --json` `TaskOutcome` 解包；三態 `writeOnly: true` 機密零 `argv` 喚醒寫入） |
| `safetyRouter.ts` | 兩階段 `resolveSandboxedUri`（`normComparePath` + `isWithinRoot` + 祖先爬升 `lstatSync`/`realpathSync.native` + 機密黑名單）、`PythonExecutableResolver` 四階實跑探針與快取、`buildCliArgvFromTask`（支援 `tasks.index.json` `cli_command_path`/`cli_positional_fields` 與剝離 `core.` 前綴）、`buildSanitizedBaseEnv` 與 `buildSanitizedHumanPtyEnvDelta`（28 鍵 `null`-Overlay） |
| `activityConsole.ts` | 純 Node.js `tokenizeConsoleCommand`（引號解析與省略 `yscb` 前綴）、`PerfLogTailer`（EOF 空白起點、UTF-8 跨塊安全切分、輪轉追蹤與 symlink 排除）、`ConsolePidTracker`（自進程 30s 寬限去重）與 `formatActivityRecord`（ANSI 等寬彩色排版） |
| `extension.ts` | 啟動協調、非阻斷雜湊異動 `[Reload Window]` 提示、0px 定寬狀態列與 diff 快取、按 `boot_id` 持久化至 `workspaceState`（`yscb.daemonErrorAck`）之背景錯誤確認與 `yscb.copyDaemonErrors`/`yscb.dismissDaemonErrors` 指令、`yscb.daemonOnline` / `yscb.daemonHover` / `yscb.hidden.<owner>` 情境切換、`hidden_modules` 0ms 樂觀更新與防連點佇列、單例 `YSCB Console` `Pseudoterminal`、通用 `yscb.node.*` 右鍵指令、選配 `vscode.git` 變動檔訂閱、`onDidChangeWindowState` 與離線快照 mtime 輪詢，以及動態 `views`（`tree`/`dashboard`）/`status_bar`/`diagnostics` 掛載 |

---

## 3. 雙閘門防漂移建置鏈

1. `extension_src/build.mjs` 使用 `esbuild` 產出零第三方依賴單檔 `assets/extension/dist/extension.js`（`< 200 KiB`），並同步寫入涵蓋全部 `extension_src/src/*.ts` SHA-256 與 `dist_sha256` 之 `assets/extension/bundle_manifest.json`。
2. 開發測試期由 `tests/test_bundle_sync.py` 檢核，靜態合規與發布期由 `contributes/dev.json` 掛載之 `vscode-support.validate_contributes_and_bundle` 雙重守門；於無 `extension_src/` 之已發布封包環境自動略過源碼樹雜湊比對。
