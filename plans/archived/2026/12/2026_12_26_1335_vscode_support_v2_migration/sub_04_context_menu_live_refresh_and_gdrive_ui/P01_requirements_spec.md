# 需求規格書 (Requirements Specification)

> **建立日期**：2026-12-27  
> **上游討論**：無（已於對話直接對齊 Q1～Q3 與背景即時刷新／離線快取診斷共識）  
> **計畫帳本**：[plan.md](./plan.md)  

> **追溯契約**：本規格書宣告之所有活躍 `FR-XX`、`EC-XX`、`NFR-XX` 編號將於 `code.p04` 與 `code.p06` 接受 `python yscb.py aw plan check` 自動化 1:1 需求追溯核驗；已廢棄條目請以刪除線 `~~FR-XX~~` 標記而非直接刪號重編。

---

## 1. 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應決策 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `vscode-support` 通用檔案／目錄右鍵選單基礎建設 | 擴充 `ViewNode`（支援可選 `resource_uri` 與 `resource_kind: "" \| "file" \| "dir"`，未指定時可由 `command.target_uri` 自動推導為檔案節點），由 `extension.ts` 透過 `contextValue` 標記（`res:file`、`res:md`、`res:dir`）與 `package.json` `view/item/context` 為所有貢獻視圖統一提供通用右鍵動作：`Open in Editor`（檔案）、`Open Preview`／`Open Preview to the Side`（`.md` 檔案）、`Reveal in Explorer`（檔案與目錄）、`Copy Relative Path`、`Copy Path`；所有路徑解析必經 `resolveSandboxedUri`。 | P0 | `[P01:DR-01]` |
| **FR-02** | `Workflow & Plans` 項目右鍵選單與結構優化 | 更新 `agents-workflow` 之 `vscode_providers.py`、`vscode_dtos.py` 與 `contributes/vscode-support.json`：① 計畫檔案節點與待辦／路線圖節點繼承 FR-01 通用檔案右鍵；② 計畫與子計畫資料夾節點（`Active Plan`、`Other Open Plans` 下各計畫與子計畫）掛載目錄 `resource_uri` 取得 `Reveal in Explorer`／`Copy Relative Path`／`Copy Path`，並透過右鍵 `item_actions`（`inline=False`）提供 `Open plan.md (Editor)`、`Open plan.md (Preview)`、非焦點計畫 `Set Active Plan`（`agents-workflow.plan_set_active`），以及僅針對已 `CLOSED` 頂層計畫之 `Archive Plan`（`agents-workflow.plan_archive`，附模態確認視窗）。 | P0 | `[P01:DR-01]` |
| **FR-03** | 背景即時刷新與離線快取防卡死修復 | 修復 `vscode-support` 擴充端後台不自動刷新與離線死快取問題：① ONLINE 狀態下，既定 `control_status` 輪詢偵測到 `tasks_handled` 遞增或 `boot_id` 變更時自動刷新所有可見貢獻視圖、狀態列與診斷（閒置時 0 額外 RPC）；② 監聽 `vscode.window.onDidChangeWindowState`，視窗重新取得焦點時執行 `rpc.tryConnectFromDisk()` 並刷新可見視圖；③ 自動為每個宣告 `offline_snapshot_uri` 的貢獻視圖／狀態列建立檔案監聽，並於 SLEEPING 狀態下低頻 `stat` 檢查 `daemon.json` 與 `offline_snapshot_uri` `mtimeMs` 變化以即時更新（嚴格不喚醒 Daemon）；④ `RpcConnectionFsm` 對啟動競態（`ECONNREFUSED`）採有界退避重試而非對同一 `boot_id` 永久黑名單。 | P0 | `[P01:DR-02]` |
| **FR-04** | `gdrive-workspace` 軟依賴接入 `vscode-support` 與離線快照 | 於 `gdrive-workspace` 之 `manifest.json` 宣告 `optional` 依賴 `vscode-support >= 2.0.0.0`，新增 `contributes/vscode-support.json`、`vscode_dtos.py`（無頭環境回退）與純唯讀 provider 任務（`vscode_view`、`vscode_status_bar`、`vscode_diagnostics`）；於 `sync`、`watch`、`init`、`clean` 完成狀態寫入後同步更新離線快照 `cache://gdrive-workspace/vscode_view.json` 與 `cache://gdrive-workspace/vscode_status_bar.json`。 | P0 | `[P01:DR-03]` |
| **FR-05** | `Google Drive Workspace` 視圖、操作按鈕與條件告警 | `gdrive-workspace` 提供：① **TreeView**（`Google Drive Workspace`）：Status 概覽（綁定狀態／未綁定引導、`active_branch`、`watch` 狀態含 `PAUSED` 原因、上次同步時間、`pending_push`、`local_quarantine` 統計、`opted_in_files` 與 `/gdws_sync` 提示，以及 **Large Files 僅呈現數量與總體積統計，不產出 Warning 節點**）、Synced Spaces & Pending Push（`/gdws_sync` 掛載概況與待推檔案清單，點擊開檔並支援 FR-01 通用右鍵）、Conflicts (N)（列出衝突檔案，點擊開檔，右鍵 `Resolve: Prefer Local` / `Resolve: Prefer Remote` 附模態確認）；② **Header Actions**：`Sync (Dry-Run)`、`Sync`、`Watch On`／`Watch Off`（或切換動作）、`Check Remote`（`status --remote`）；③ **Status Bar**：僅在存在衝突或 `watch_paused_reason` 非空時條件顯示警告膠囊（健康時 `visible=False` 隱藏）；④ **Problems 面板**：僅投影 `conflicts` 為 `error`，**嚴格不投影任何 Large File 警告**。 | P0 | `[P01:DR-03]` |

---

## 2. 邊界與異常情況 (Edge Cases & Failure Modes)

> **防禦原則**：逐條界定非法輸入、空值、併發／中斷或外部依賴失效之確定性錯誤碼與恢復行為，嚴禁以靜默回傳空值掩蓋異常。

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 通用右鍵目標路徑指向機密黑名單（`config.local`、`.env`、`daemon.json` 等）、跳脫工作區、懸空 symlink 或檔案已刪除 | `resolveSandboxedUri` 拋出 `ACCESS_DENIED` 並顯示錯誤訊息拒絕執行；若檔案已不存在則提示 `File does not exist yet` 不拋未捕獲例外。 |
| **EC-02** | Daemon 啟動寫入 `daemon.json` 短暫尚未 `listen()`，或跨端 Bind Mount 殘留異端 `daemon.json`／已死進程 `daemon.json` | 跨端 `workspace_root` 必於 0 次 TCP 建連攔截；同端 `ECONNREFUSED` 採有限次數（上限 3 次、指數退避）重試後靜默回退 `SLEEPING`，避免連線風暴；離線快照損毀或缺失時安全降級回退 `workspaceState` 快取或 `empty_message`。 |
| **EC-03** | `gdrive-workspace` 尚未綁定 `root_folder_id`、無 `/gdws_sync` 空間掛載、`state.db` 尚未建立或工作區未安裝 `vscode-support`（無頭環境） | 無頭環境使用 `vscode_dtos.py` 回退類別零 `ImportError`；未初始化／缺 DB 時 `vscode_view`、`vscode_status_bar`、`vscode_diagnostics` 嚴格唯讀零建庫零網路，並回傳清晰引導節點。 |
| **EC-04** | 使用者取消衝突解決（`Prefer Local`/`Prefer Remote`）或計畫歸檔（`Archive Plan`）模態確認；或透過 `hidden_modules` 隱藏 `gdrive-workspace` / `agents-workflow` | 取消確認時 0 任務派發、0 副作用；隱藏模組時同步暫停其 TreeView、條件狀態列膠囊、Diagnostics 並清除離線輪詢，且解除隱藏後即時恢復刷新。 |

---

## 3. 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 零喚醒與零網路／TTL 污染 | 背景刷新、離線 `daemon.json`/`offline_snapshot_uri` 檢查、`control_status` 輪詢與 `gdrive-workspace` 視圖／狀態列／診斷 provider 100% 不得喚醒休眠 Daemon、不得刷新 Daemon Idle TTL、不得發起任何 Google Drive 遠端 API 請求。 |
| **NFR-02** | 打包體積與全模組零領域偏見 | `yscb/source/vscode-support/assets/extension/dist/extension.js` 體積維持 `< 200 KiB` 且與 `bundle_manifest.json` SHA-256 100% 吻合；`vscode-support` 通用右鍵與即時刷新機制零硬編碼任何業務模組 ID；`agents-workflow` 與 `gdrive-workspace` 僅以 `optional` 軟依賴接入 `vscode-support`。 |
| **NFR-03** | 測試與文檔合規紀律 | TS 擴充通過 `npm run typecheck && npm run build && npm test`；異動模組皆通過 `dev check <mod> --strict` 與預設軌道 `dev test <mod> -j 2`（不濫用 `--all-scopes`）；同步雙層知識庫文檔並通過 `kdb docs check --strict`。 |

- **既有知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)**：已查閱 `docs/vscode-support/DESIGN_NOTES.md`（`DN-01`~`DN-05`）與 `dev-mod-vscode-support` 紅線：修改 `vscode-support/sdk.py` 後須先 `dev build vscode-support && install vscode-support@build --force` 再跑下游（`agents-workflow`、`gdrive-workspace`）沙盒測試；修改 `extension_src/src/*.ts` 必重編產出 `dist/extension.js` 與 `bundle_manifest.json`；`view/item/context` 識別碼須嚴格遵守 `CONTRIB_ID_PATTERN`（`^[a-z][a-z0-9_]{0,63}$`）；`TerminalOptions.env` 必維持 `null`-Overlay 淨化。
