# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：
  1. **通用 VS Code 儀表板、右鍵選單與背景即時刷新底座 (`vscode-support`)**：擴充 `ViewProtocol v1` 支援 `render_mode="dashboard"`、`ViewHeaderCard`、`ViewMetricItem`、`ViewNode.resource_uri`/`resource_kind`、`ViewActionSpec.local_command`/`run_in_terminal` 及零領域偏見 `include_git_changes`/`git_changes_exclude_uris`；補齊全視圖 6 項通用檔案／目錄右鍵選單（含側邊欄 `webview/context`）、`DaemonRefreshTracker` 防自循環刷新、離線快照 mtime 輪詢（零喚醒）與 `ECONNREFUSED` 啟動競態有界重試。
  2. **精簡定高 `Daemon & Runtime` 與獨立 `Daemon Profiling` 視圖 (`vscode-support` + `core`)**：`Daemon & Runtime` 收斂為 `PID:Port · UP`、單排 `MEM`/`HEALTH`（含 `{n}T`）、灰階單行 `IN-FLIGHT`（450ms Hover 詳情）與懸停顯現標題動作；剖析細節拆分為獨立 `Daemon Profiling`；`core` Daemon 將所有內部背景任務（排程、空間異動、脫鉤事件、組態通知、髒批次）一併登記進 `in_flight_tasks`。
  3. **`Workflow & Plans` 儀表板升級 (`agents-workflow`)**：切換為 `dashboard` 模式與 `include_git_changes`（排除 `aw.plans://`），提供 `↑ Parent`、無色圓點 `#XX Title Case`、整卡點擊開 `plan.md`、攤平非 `plan.md` 計畫文件與 1px 細灰分隔線、去粗體摺疊群組及計畫／`Backlog & Queue` 右鍵動作。
  4. **`Google Drive Workspace` 定高儀表板整合 (`gdrive-workspace`)**：以可選依賴與無頭 DTO 回退提供零建庫、零網路純唯讀儀表板（2×2 KPI、Large Files 僅統計零告警、純衝突條與 Problems 診斷、條件狀態列、離線快照與 `watch toggle`）。
- **關鍵設計取捨**：側邊欄 `WebviewView` `webview/context` 採自訂 `yscbViewId` 避開 VS Code 僅匹配編輯器 `WebviewPanel` 的陷阱；嚴格 CSP 下改以內聯 SVG `<rect width="..."/>` 呈現動態條狀圖；`DaemonRefreshTracker` 預扣擴充自發 RPC 額度杜絕每 2 秒自循環刷新。
- **驗證成果摘要**：TS 13/13 PASS（`dist/extension.js = 133,847 B < 200 KiB`）、`dev check --all --strict` 10/10 PASS、`core` 113/113 PASS、`vscode-support` 20/20 PASS、`agents-workflow` 43/43 PASS、`gdrive-workspace` 28/28 PASS、`kdb docs check --strict` 48 篇 0 errors / 0 warns；開發者實機 Reload 驗收簽核通過。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/vscode-support/sdk.py` | Modify | 新增 `ViewHeaderCard`、`ViewMetricItem`、`ContributedViewSpec.render_mode`/`include_git_changes`/`git_changes_exclude_uris`、`ViewNode.resource_uri`/`resource_kind`、`ViewActionSpec.local_command`/`run_in_terminal` |
| `yscb/source/vscode-support/vscode_support/ext_synthesizer.py` | Modify | 合成 `yscb.daemonProfiling`、通用 `view/item/context` 與 `webview/context`（`yscbViewId`）、`yscb.daemonHover` 標題按鈕與 `type: "webview"` 視圖 |
| `yscb/source/vscode-support/extension_src/src/dashboardWebview.ts` | New | Nonce CSP 儀表板與剖析渲染器（`Daemon & Runtime`、`Daemon Profiling`、通用貢獻儀表板、單色 Codicon SVG、450ms Hover Tooltip） |
| `yscb/source/vscode-support/extension_src/src/{extension,types,viewCoordinator,rpcClient,offlineStore}.ts` | Modify | `DaemonRefreshTracker`、`vscode.git` 變動檔訂閱、`yscb.node.*` 右鍵指令、`yscb.daemonHover` 狀態、離線快照 mtime 輪詢與 RPC 啟動競態有界重試 |
| `yscb/source/vscode-support/assets/extension/{dist/extension.js,bundle_manifest.json}` | Modify | 重新打包單檔擴充（`133,847 B`）並同步雜湊清單 |
| `yscb/source/vscode-support/{extension_src/build.mjs,extension_src/test/extension.test.mjs,tests/test_ext_synthesizer.py}` | Modify | 補齊 `dashboardWebview` 測試打包與完整單元／合成回歸斷言 |
| `yscb/source/core/core/execution/daemon/service.py` | Modify | 將內部背景任務（`_dispatch_bg_task`、脫鉤事件、組態通知、監控髒批次）納入 `in_flight_tasks` 即時快照 |
| `yscb/source/core/tests/_runtime_daemon_suite.py` | Modify | 新增 `_dispatch_bg_task` 進入 `in_flight_tasks` 與結束零洩漏探針 |
| `yscb/source/agents-workflow/{agents_workflow/vscode_dtos.py,agents_workflow/vscode_providers.py,contributes/vscode-support.json,tests/test_plan_engine_and_backlog.py}` | Modify | 升級 `Workflow & Plans` 儀表板、卡片點擊開 `plan.md`、隱藏重複 `plan.md` 節點、`Changed Files` 過濾與計畫／儲備右鍵選單 |
| `yscb/source/gdrive-workspace/{manifest.json,module_entry.py,gdrive_workspace/reconciler.py,tests/test_watcher_and_cli.py}` | Modify | 宣告可選依賴 `vscode-support`、新增 `watch toggle`、同步摘要快照落盤與完整單測 |
| `yscb/source/gdrive-workspace/{contributes/vscode-support.json,gdrive_workspace/vscode_dtos.py,gdrive_workspace/vscode_providers.py}` | New | `Google Drive Workspace` 純唯讀零建庫儀表板、條件狀態列與純衝突 Problems 診斷提供者 |
| `docs/{vscode-support,gdrive-workspace,agents-workflow,core}/*.md`、`yscb/source/{vscode-support,gdrive-workspace}/README.md` | Modify | 雙層文檔同步（規格、架構、查表、防坑 ADR 與模組 README） |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/vscode-support/{spec,design,reference}.md`、`docs/gdrive-workspace/{README,spec}.md`、`docs/agents-workflow/{spec,reference}.md`、`docs/core/execution.md` | 已更新 | 已實讀並對齊 `render_mode`、通用右鍵、儀表板、`gdrive-workspace` 選配整合與 `in_flight_tasks` 背景覆蓋 |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/vscode-support/DESIGN_NOTES.md` | 已更新 | 補錄 `DN-06`（側邊欄 `WebviewView` `yscbViewId`、CSP SVG 寬度條與 `DaemonRefreshTracker` 防自循環） |
| **微觀 (Docstrings & README)** | `yscb/source/{vscode-support,gdrive-workspace}/README.md` 與本次異動源碼 | 已更新 | 公開 DTO／方法 Docstrings 與模組隨包 README 與實作一致，零工單編號殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(vscode-support): add dashboard views, context menus, live refresh, and gdrive-workspace UI
```
