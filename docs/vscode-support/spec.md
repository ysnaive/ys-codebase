---
doc_type: "coding.spec"
status: "active"
source_paths:
  - "yscb/source/vscode-support/sdk.py"
  - "yscb/source/vscode-support/module_entry.py"
  - "yscb/source/vscode-support/vscode_support/workspace_sync.py"
  - "yscb/source/vscode-support/extension_src/src/rpcClient.ts"
  - "yscb/source/vscode-support/extension_src/src/configWebview.ts"
  - "yscb/source/vscode-support/extension_src/src/safetyRouter.ts"
  - "yscb/source/vscode-support/extension_src/src/activityConsole.ts"
  - "yscb/source/vscode-support/extension_src/src/dashboardWebview.ts"
related_docs:
  - "./README.md"
  - "./design.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-28"
---

# `vscode-support` 2.0 下游使用端規格書 (`spec`)

本文件為 `vscode-support` 2.0 的**外部可觀測行為唯一真理（SSOT）**，界定 CLI 投影、Pylance SDK 橋接、路線 A 本地擴充與 `Contributes 2.0` 擴充點之預期契約與軟體缺陷判準。

---

## 1. 工作區投影與可逆拆卸契約

1. **僅託管 6 個頂層鍵與無損 JSONC**：
   - `yscb vscode sync` 僅修補 `.vscode/settings.json` 中 6 個 2.0 託管頂層鍵（`python.analysis.stubPath`、`python.analysis.extraPaths`、`files.watcherExclude`、`search.exclude`、`json.schemas`、`_yscb_managed`），100% 保留手寫註解、非託管鍵與既有非託管尾逗號。
   - 連續兩次在無異動下執行 `sync` 必須為 **Zero-Touch**（`settings_updated=False`，檔案 `mtime_ns` 不變）。
   - 若 `.vscode/settings.json` 非頂層物件或語法損毀，立即拋出 `ErrorCode.CONFIG_INVALID` 拒絕覆寫。
2. **防 `yscb.py` 遮蔽之 Regular Package 橋接**：
   - `sync_pylance_stubs=true` 時於 `cache://@/typings/yscb/` 與 `<pkg>/` 建立空 `__init__.py` 並鏡像 `sdk.py` 或 `sdk/**/*.py`，同時寫入 `python.analysis.stubPath` 優先於根目錄 `./yscb.py`。
   - 若使用者已於 `.vscode/settings.json`、`pyrightconfig.json` 或 `pyproject.toml` 設定非受管 `stubPath`，必須保留使用者設定並於報告 `warnings` 回報衝突。
3. **完全可逆與精確自身卸載**：
   - `yscb vscode revert` 或移除 `vscode-support` 自身時，完整還原 `_yscb_managed` 設定並刪除 `.vscode/schemas/`、`.vscode/extensions/yscb-vscode/` 與 `cache://@/typings/`。
   - 移除其他模組不觸發 `revert`，僅由後續 `WORKSPACE_RELOADED_EVENT` 增量剔除其橋接、Schema 與視圖。
   - 將 `sync_local_extension=false` 或 `sync_pylance_stubs=false` 後執行 `sync`，須主動刪除對應受管目錄。

---

## 2. 路線 A 本地擴充、休眠零喚醒與機密保護契約

1. **多版本隔離與 Dev Container 同域**：
   - 合成之 `.vscode/extensions/yscb-vscode/package.json` 固定宣告 `"extensionKind": ["workspace"]` 與小寫容器 `yscb-explorer`，確保遠端容器內執行且零全域 `.vsix` 衝突。
   - 當 `daemon.json` 不存在或其 `workspace_root` 與當前環境 `realYscbRoot` 不符（如宿主機殘留於 Bind Mount）時，擴充維持 `SLEEPING` 態並執行 **0 次 TCP 建連**與 **0 次背景冷啟動 Python**。
2. **Core Daemon 觀測、錯誤確認、宣告式儀表板、零 Idle TTL 污染與背景即時同步**：
   - 內建單一 0px 固定寬度底部狀態列膠囊（文字恆為 `<icon> YSCB`，僅切換前方圖示與警示底色；點擊開啟側邊欄，常態 Hover 顯示粗粒度防閃爍遙測）、定高精簡儀表板 `Daemon & Runtime`（`PID:Port · UP`、單排 `MEM`/`HEALTH` 含 `{n}T`、單行灰階 `IN-FLIGHT` 附 450ms Hover 詳情、標題列按鈕於滑鼠移入儀表板時顯示）、居中貢獻視圖、獨立 `Daemon Profiling` 視圖（`Workers & Schedules`、`Perf Timings` SVG 柱狀圖、`Diagnostics & Locks`、`Logs & URI Spaces`）與置底 `Modules & Config`。
   - **紅色錯誤膠囊與按 `boot_id` 隔離之錯誤日誌懸浮卡**：當 `degraded_modules` 非空或存在未確認之背景錯誤（`unackedCount > 0`）時，底部狀態列膠囊轉為紅色錯誤態（`$(error) YSCB`，`severity="error"`）且 Hover 顯示錯誤日誌卡（含 `Copy`、`Close` 與 `Daemon Log` 快捷動作）；`Daemon & Runtime` 之 `HEALTH` KPI 同步亮紅並於懸停／點擊彈出錯誤日誌懸浮卡（`Copy` / `Close`）。點選 `Close` 僅於 `workspaceState` 針對當前 Daemon `boot_id` 記錄已確認錯誤筆數，立即消除紅燈警示；後續新增背景錯誤或 Daemon 重啟換發新 `boot_id` 時自動重新浮現。
   - 貢獻視圖支援 `render_mode: "tree" | "dashboard"`（`ViewHeaderCard`、`ViewMetricItem`、CSP 安全內聯單色 SVG）：儀表板標頭卡支援 `breadcrumb_*` 渲染頂部 `↑` 父計畫連結以承載傘狀子計畫焦點切換 UI（當前活躍子計畫卡片置頂，父計畫與同儕折疊列於下方），進度列 `n / m` 計數採不可裁切優先排版（步驟標籤隨寬度省略，計數固定完整保留）；同時支援通用檔案／目錄右鍵選單（`Open in Editor`、`Open Preview`、`Open Preview to the Side`、`Reveal in Explorer`、`Copy Relative Path`、`Copy Path`，涵蓋原生 TreeView 與 Webview `webview/context`）以及零領域偏見之 `vscode.git` 變動檔整合（`include_git_changes` 與 `git_changes_exclude_uris`）。
   - 在線心跳僅發 `CONTROL_STATUS`（`stream_id=0`）；拉取視圖／狀態列／診斷 `@task` 固定 `priority="background"` 與 `allow_conditional=false`，**0 次刷新 Daemon Idle TTL**；透過 `DaemonRefreshTracker` 扣除擴充自發 RPC 僅於外部任務異動 `tasks_handled` 時背景更新，並搭配視窗切回重整、自動監看 `offline_snapshot_uri` 離線 mtime 輪詢（零喚醒）與 `ECONNREFUSED` 啟動競態有界重試自癒。
   - 檔案事件經 `350 ms` debounce、Single-Flight `dirty` 合併、視圖可見性閘門與全域最多 `4` 筆並發上限節流；`ViewNodeCommand` 支援選配 `preview: bool = False`（對 `.md` 呼叫原生 `markdown.showPreview`）。
3. **`hidden_modules` 本機隱藏與 Pylance 解耦契約**：
   - 開發者可於 `config.local`（或透過 `Modules & Config` 行內眼睛按鈕採 0ms 樂觀更新寫回）設定 `hidden_modules`，經 `views[].when: "!yscb.hidden.<owner>"` 與 `setContext` 零重載徹底隱藏／還原對應模組之貢獻視圖折疊區塊、清空診斷並暫停其背景輪詢；`core` 與 `vscode-support` 內建系統視圖永不被隱藏防鎖死，且 Pylance `yscb.<mod>.sdk` 橋接 100% 不受影響。
4. **互動控制台與全域活動串流 (`YSCB Console`)**：
   - 於 `Daemon & Runtime` 標題列與 Command Palette 提供單例 `vscode.Pseudoterminal`（`yscb.openConsole`）：初開維持空白從 EOF 增量 tail `cache://logs/perf/*.jsonl`（零喚醒、零 Idle TTL 污染、涵蓋 AI Agents／其他終端／`--cold`），以 ANSI 色彩等寬格式印出跨進程指令而不打斷當前輸入行，預設隱藏 `[EVENT]` 並提供 `:events` 切換；支援省略前綴直接輸入 `<mod> <cmd>`，透過安全引號 Tokenizer 與 `spawn(..., { shell: false })` 以淨化 Human 環境執行並過濾自身 `pid` 防重複回顯。
5. **Config GUI 與機密零 `argv` 鐵律**：
   - 休眠態開啟 Config GUI 零進程直讀 `.vscode/schemas/config/<mod>.schema.json` 與 `config/<mod>/config.project.json`，絕不以 Node.js 直讀 `config.local`；手動點選「載入本機層」或修改非機密項走 `--cold --json`（旗標嚴格置於 `--` 之前，值以 `JSON.stringify` 編碼）。
   - `writeOnly: true` 機密欄位鎖定 `Local` 層且**永不進入 CLI `argv`**；休眠態寫入新機密時，先執行無參 `daemon start` 等待 `HELLO_ACK` 後經本機 `127.0.0.1` TCP RPC 寫入，錯誤日誌零回顯 `payload` 與 `auth_token`。
6. **免 Shell 真實 PTY 與兩階段沙盒**：
   - 互動／變更任務透過 `createTerminal({ shellPath, shellArgs, env })` 搭配 28 鍵 `null`-Overlay 淨化直接啟動 Python（零 Shell 拼接、零 `sendText()`，確保 `CallerMode.HUMAN_TTY`）。
   - `open_file`、`open_diff` 與 `diagnostics` 經兩階段 `SemanticUri` `realpathSync.native` 沙盒檢核，攔截 `..`、`:`、未綁定 `@/`、禁止協定、兄弟前綴 `/proj2`、懸空／越界 Symlink 與機密黑名單。

---

## 3. 預期行為 vs. 軟體缺陷（Bug）快速判定表

| 觀測現象 | 判定 | 規範依據 |
| :--- | :---: | :--- |
| Dev Container 內偵測到宿主機路徑 `daemon.json` 仍顯示 `SLEEPING` 不連線 | **預期行為** | §2.1 同端 `workspace_root` 隔離防誤連宿主機 Daemon |
| 使用者已在 `pyrightconfig.json` 設定 `stubPath`，`sync` 僅發告警未覆寫 | **預期行為** | §1.2 尊重非受管 `stubPath` |
| 休眠態修改 `writeOnly: true` 機密時短暫啟動 Daemon 再寫入 | **預期行為** | §2.3 機密明文嚴禁進入 CLI `argv` |
| `sync` 在無異動時重複改寫 `.vscode/settings.json` 或於末項殘留尾逗號 | **軟體缺陷 (Bug)** | §1.1 違反 Zero-Touch 與託管鍵零尾逗號契約 |
| 擴充背景輪詢導致常駐 Daemon 無法於 Idle TTL 到期後休眠 | **軟體缺陷 (Bug)** | §2.2 違反零 Idle TTL 污染契約 |
| 貢獻項含 `-`、`.`、`||` 之 `view_id` 或重複 `ViewActionSpec.id` 通過檢查 | **軟體缺陷 (Bug)** | 違反 `CONTRIB_ID_PATTERN` 白名單防注入契約 |
