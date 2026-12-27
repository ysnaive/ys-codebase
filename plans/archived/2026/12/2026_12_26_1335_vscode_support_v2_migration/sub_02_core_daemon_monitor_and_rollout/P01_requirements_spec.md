# 需求規格書 (Requirements Specification)

> **建立日期**：2026-12-26  
> **上游討論**：對話收斂（參考遠端 `contributes/vscode-support.json` 跨模組治理規格後採分散設計，本子計畫先聚焦 Core Daemon 監測、底座 `hidden_modules`、開發攔截技能與母倉實機落地）  
> **計畫帳本**：[plan.md](./plan.md)  

> **追溯契約**：本規格書宣告之所有活躍 `FR-XX`、`EC-XX`、`NFR-XX` 編號將於 `code.p04` 與 `code.p06` 接受 `python yscb.py aw plan check` 自動化 1:1 需求追溯核驗；已廢棄條目請以刪除線 `~~FR-XX~~` 標記而非直接刪號重編。

---

## 1. 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應決策 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | Core Daemon 完整遙測上樹 | 擴充 `Daemon & Runtime` 樹狀視圖（`viewCoordinator.ts` / `types.ts`），完整投影 `DaemonStatusSnapshot` 既有欄位：`uptime_sec`（格式為易讀時長）、`degraded_modules`（異常紅標列出降級模組）、`background_error_count` 與 `recent_background_errors`（展開顯示 `code`/`source_task`/`message`）、`active_locks`（`resource_key`、`mode`、holder、`held_ms`、`fg/bg waiters`）、`quiesce_state`（僅在 `draining`/`quiesced`/`resuming`/`reloading_*`/`waiters > 0` 時出現警示節點）、`in_flight_tasks` 之 `priority`/`trace_id`，以及精確對齊 `WorkerProcessSnapshot`（`group`/`pid`/`alive`/`rss_mb`/`peak_rss_mb`/`recycle_count`/`last_recycle_reason`），不可出現錯位欄位 `?`。 | P0 | [P01:DR-01] |
| **FR-02** | Core Daemon 底部狀態列常駐膠囊 | 於 `extension.ts` 內建一顆 Core Daemon 專屬 `StatusBarItem`，反映 `RpcConnectionFsm` 與最新 `DaemonStatusSnapshot`：`SLEEPING` 低調顯示休眠態、`CONNECTING` 顯示連線中、`ONLINE` 顯示狀態／RSS／剩餘 TTL；當 `degraded_modules` 非空、`background_error_count > 0` 或處於 `quiesce_state` 時套用對應警示背景色與提示摘要。點擊膠囊彈出 QuickPick 快速操作（聚焦 `Daemon & Runtime` 視圖、Start / Reload / Stop Daemon、Refresh All、開啟最新 Daemon 日誌），休眠時點擊不會未經確認就隱性喚醒。 | P0 | [P01:DR-01] |
| **FR-03** | Daemon 日誌與 Perf 追蹤直開捷徑 | 於 `Daemon & Runtime` 樹新增 `Logs & Diagnostics` 捷徑節點，支援單擊直接開啟 `cache://logs/daemon/` 下最新 `.jsonl` 與 `cache://logs/perf/` 下最新 `.jsonl`；`Recent Perf Timings` 中來自磁碟之條目附帶來源檔路徑並可單擊開啟。所有路徑解析必須經 `resolveSandboxedUri`（無持久化句柄、禁路徑穿越與 symlink 逃逸）。 | P0 | [P01:DR-01] |
| **FR-04** | `hidden_modules` 本機個人化隱藏開關 | 於 `VscodeSupportConfig`（`sdk.py`）新增 `hidden_modules: tuple[str, ...] = ()` 並支援 `config.local` 本機覆寫；`ext_synthesizer.py` 與 `extension.ts` 支援讀取有效 `hidden_modules`，對名列其中的模組零重載收合其貢獻之 `views`、`status_bar` 與 `diagnostics` 並暫停其背景輪詢；於 `Modules & Config` 視圖為模組節點提供行內眼睛按鈕（Hide / Unhide）透過受控寫入寫入 `config.local` 並即時刷新，且 **100% 不影響** Pylance `yscb.<mod>.sdk` 橋接與 `extraPaths`。 | P0 | [P01:DR-03] |
| **FR-05** | 母倉被動攔截技能 `dev-mod-vscode-support` | 於 `yscb/config/agents-workflow/skills/dev-mod-vscode-support/SKILL.md` 建立母倉開發期攔截手冊（涵蓋雙半部同步、`bundle_manifest.json` 雜湊、`npm --no-bin-links`、JSONC 編輯序、`stubPath` 防 `yscb.py` 遮蔽、`TerminalOptions.env` `null`-Overlay、RPC v2 零 TTL 污染、建置測試與熱部署順序），登記於 `yscb/config/agents-workflow/contribute.json` 與 `snippets/dev_mod_routing.md`，並執行 `python yscb.py aw compile && python yscb.py aw release` 零錯誤投影至 `AGENTS.md` 與宿主技能目錄。 | P1 | [P01:DR-03] |
| **FR-06** | 母倉實機落地與 1.x `.vscode/settings.json` 切換 | 完成 `vscode-support` 編譯與本地安裝（`dev build vscode-support && install vscode-support@build --force`）；清除母倉 `.vscode/settings.json` 中殘留之 1.x `_yscb_managed`、`./ys_codebase/...` `extraPaths`、`1.x` `analysisExclude` 與 `1.x` `json.schemas`（保留開發者手寫之 `git.*`、`markdown.*`、`terminal.*`、`files.exclude` 等個人設定）；執行 `python yscb.py vscode sync` 物化 `.vscode/extensions/yscb-vscode/`、`.vscode/schemas/` 與 `cache://@/typings/yscb/` 並通過 `vscode status` 驗證，供開發者於 VS Code 實機驗收。 | P0 | [P01:DR-02] |

---

## 2. 邊界與異常情況 (Edge Cases & Failure Modes)

> **防禦原則**：逐條界定非法輸入、空值、併發／中斷或外部依賴失效之確定性錯誤碼與恢復行為，嚴禁以靜默回傳空值掩蓋異常。

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | Daemon 處於 `SLEEPING` 狀態，或 `.cache/logs/daemon/`、`.cache/logs/perf/` 尚無任何日誌檔 | 狀態列維持低調 `SLEEPING` 且絕不主動喚醒 Daemon；樹狀日誌節點顯示 `No log file yet`，點擊不存在檔案時透過 `resolveSandboxedUri` 友善提示 `File does not exist yet` 而不拋未捕捉例外。 |
| **EC-02** | `VscodeSupportConfig.hidden_modules` 含非字串、非法模組 ID 字元、重複項目，或將 `core` / `vscode-support` 自身列入 | `VscodeSupportConfig.__post_init__` 驗證每個條目皆符合合法模組 ID（`^[a-z][a-z0-9_-]{0,63}$`），非法值即拋 `ValueError`；執行期去重排序；內建 `Daemon & Runtime`、`Modules & Config` 與 `Tasks & Spaces` 永不因 `hidden_modules` 消失，避免鎖死無法取消隱藏。 |
| **EC-03** | `recent_background_errors`、`active_locks`、`in_flight_tasks`、`degraded_modules` 或 `quiesce_state` 為空、缺欄或筆數極大 | 異常群組（`degraded_modules`、`quiesce_state`、`active_locks`、`recent_background_errors`）為空／未觸發時精簡折疊或僅於有內容時展開，避免樹狀噪音；所有動態節點數受上限截斷保護（不超過 `MAX_VIEW_TOTAL_NODES`），缺欄時採安全預設字串而不產生 `undefined`/`NaN`。 |
| **EC-04** | 清理母倉 `.vscode/settings.json` 1.x 殘留後重覆執行 `python yscb.py vscode sync` 或後續執行 `vscode revert` | 首次 `vscode sync` 乾淨接管 6 個 2.0 託管鍵並 100% 保留開發者手寫非託管設定與註解；第二次 `vscode sync` 必回報 `changed=False`（冪等零雜訊）；`vscode status` 回報零漂移。 |

---

## 3. 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 效能與體積 | Core Daemon 狀態列與 `Daemon & Runtime` 樹共用單一 `CONTROL_STATUS` 快照輪詢，不新增額外 RPC 頻次且 0 次刷新 `IdleTtlMonitor`；打包產物 `assets/extension/dist/extension.js` `< 200 KiB` 且 `bundle_manifest.json` 雜湊 100% 一致。 |
| **NFR-02** | 品質與測試門檻 | Node.js TypeScript 型別檢查與測試（`npm run typecheck && npm run build && npm test`）、`dev check --all --strict`、`dev test vscode-support --all-scopes -j 2`、`aw compile` 與 `kdb docs check --strict` 全數 0 Error / 0 Warning。 |
| **NFR-03** | 範疇與分散邊界 | 遵循分散設計原則，本子計畫不修改 `agents-workflow`、`knowledge-db`、`dev`、`ast` 等下游業務模組之業務源碼，亦不新增下游業務模組之 `contributes/vscode-support.json`（僅限 `yscb/source/vscode-support/`、`yscb/config/agents-workflow/`、母倉 `.vscode/settings.json` 與 `docs/vscode-support/`）。 |

- **既有知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)**：已查閱 `docs/vscode-support/{README,spec,design,reference,DESIGN_NOTES}.md`（DN-01 `stubPath` 防 `yscb.py` 遮蔽、DN-02 單行 JSONC 同偏移序號、DN-03 `TerminalOptions.env` 顯式 `null`-Overlay、DN-04 `isSameEndpointWorkspace` 與 `virtiofs` `npm --no-bin-links`、DN-05 `.jsonl` Buffer 先找 `0x0A`）及 `core/core/surface/bootstrap/system_render.py` 既有 `DaemonStatusSnapshot` / `WorkerProcessSnapshot` 序列化欄位契約。
