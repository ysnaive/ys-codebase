# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：
  1. **Core Daemon 實機監測強化**：擴充 `Daemon & Runtime` 樹狀視圖完整投影 `DaemonStatusSnapshot` 全遙測（`uptime_sec`、`degraded_modules`、`quiesce_state`、`active_locks`、`background_error_count` / `recent_background_errors`、`in_flight_tasks`、`WorkerProcessSnapshot` 全欄位），收斂側邊欄為 2 面板（收折 `URI Spaces` 與 `Logs & Diagnostics` / `Recent Perf Timings` 至 `Daemon & Runtime`，0 筆動態區塊按需顯示），並新增定寬單一底部狀態列膠囊（`READY` / `RUNNING` / `RELOAD` / `OFFLINE`，點擊直開 Panel，Hover 顯示粗粒度防閃爍 Markdown 遙測與快捷動作）、收合限定標題與 `yscb.daemonOnline` 狀態感知按鈕。
  2. **VS Code Settings 風格 Config GUI 與 `hidden_modules` 本機隱藏**：重構 `configWebview.ts`（`Project`/`Local` 分頁、關鍵字過濾、布林開關、字串陣列 Chips、多行 JSON 編輯框與 `Reset Local`）；於 `VscodeSupportConfig` 新增 `hidden_modules` 並實作 0ms 樂觀更新與序列防連點佇列，零重載隱藏模組 UI 且 100% 保留 Pylance `yscb.<mod>.sdk` 橋接。
  3. **品牌視覺與預設 TTL 調優**：以附圖裁切去背產出 `256×256` RGBA `yscb-icon.png` 主圖示與統一風格實心 `YS` Activity Bar `yscb-activity.svg`；將 `core` 範本／程式預設與母倉 `idle_timeout_sec` 調為 `600.0`。
  4. **母倉治理與實機落地**：建立被動攔截技能 `dev-mod-vscode-support` 並透過 `aw release` 注入 `AGENTS.md`；熱部署 `core@build` 與 `vscode-support@build`，清除 `.vscode/settings.json` 1.x 殘留並完成 `yscb vscode sync` 實機冪等接管。
- **關鍵設計取捨**：`hidden_modules` 僅輸出至 `yscb-workspace.json` 不改動 `package.json`（確保零視窗重載），`core`/`vscode-support` 內建系統視圖防鎖死、`stub_bridge.py` 永不讀取 `hidden_modules`；狀態列與 `Daemon & Runtime` 共用單一 `CONTROL_STATUS` 輪詢（零 Idle TTL 污染），Tooltip 採粗粒度分鐘／整數與字串 diff 快取根治 2 秒 Hover 閃爍。
- **驗證成果摘要**：TS `tsc --noEmit` 0 errors、`dist/extension.js=69802B (<200KiB)`、Node.js `8/8 PASS`；`dev check --all --strict` `8/8 PASS`；`dev test vscode-support --all-scopes -j 2` `15/15 PASS`；`core` `test_daemon_shell_and_controls` `1/1 PASS`；`kdb docs check --strict --cold` 44 篇託管文檔 `0 errors / 0 warns`；母倉 `vscode sync` 雙次冪等通過且開發者實機 UX 驗收簽核 `[測試通過]`（最終一輪僅微調 `yscb-activity.svg` 靜態向量資源並完成打包熱部署與 `vscode sync`）。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/vscode-support/sdk.py` | Modify | 新增 `MODULE_ID_PATTERN` 與 `VscodeSupportConfig.hidden_modules` 驗證去重 |
| `yscb/source/vscode-support/configurable/config.project.json.tmpl` | Modify | 預設組態範本補列 `"hidden_modules": []` |
| `yscb/source/vscode-support/vscode_support/ext_synthesizer.py` | Modify | 輸出 `hidden_modules`、2 面板精簡、`yscb-icon.png` 掛載、狀態感知 `view/title` 與隱藏行內命令 |
| `yscb/source/vscode-support/extension_src/src/types.ts` | Modify | 擴充 `WorkspaceManifest.hidden_modules`、`DaemonStatusBarState` 與 `DaemonLogShortcuts` |
| `yscb/source/vscode-support/extension_src/src/offlineStore.ts` | Modify | 新增無句柄 `findLatestLogUri` 與 `readRecentPerfLogs` symlink 過濾及 `source_uri` |
| `yscb/source/vscode-support/extension_src/src/viewCoordinator.ts` | Modify | 擴充 Daemon 全遙測按需上樹、定寬四態防閃爍狀態列、收合標題、`URI Spaces` 與 `setSuspended` |
| `yscb/source/vscode-support/extension_src/src/configWebview.ts` | Modify | 重構為 VS Code Settings 風格雙層分頁表單（搜尋、開關、Chips、JSON 與 `Reset Local`） |
| `yscb/source/vscode-support/extension_src/src/extension.ts` | Modify | 接線單一定寬狀態列＋diff 快取、收合限定標題、`yscb.daemonOnline`、`hidden_modules` 樂觀更新與日誌直開 |
| `yscb/source/vscode-support/assets/extension/dist/extension.js` | Modify | 重建單檔執行期 bundle（`69,802 B`） |
| `yscb/source/vscode-support/assets/extension/bundle_manifest.json` | Modify | 同步 7 支 TS 源碼與 bundle SHA-256 校驗清單 |
| `yscb/source/vscode-support/assets/extension/resources/yscb-activity.svg` | Modify | 重繪實心 `YS` Activity Bar 單色向量圖示（左右 6% 留白、寬切線、頭尾加重） |
| `yscb/source/vscode-support/assets/extension/resources/yscb-icon.png` | New | 去背 `256×256` RGBA 圓角 YS 擴充主圖示 |
| `yscb/source/vscode-support/tests/test_ext_synthesizer.py` | Modify | 補測 `hidden_modules` 校驗、`package_json_sha256` 穩定、Pylance 存留、2 面板與 `yscb-icon.png` |
| `yscb/source/vscode-support/extension_src/test/extension.test.mjs` | Modify | 補測 Daemon 全遙測、定寬四態＋`RELOAD`、防閃爍 Tooltip、日誌沙盒與 `setSuspended` |
| `yscb/source/vscode-support/README.md` | Modify | 同步 `hidden_modules`、2 面板與底部狀態列說明 |
| `yscb/source/vscode-support/assets/config_guide.md` | Modify | 補充 `hidden_modules` 本機層設定建議 |
| `yscb/source/core/configurable/config.project.json.tmpl` | Modify | 新工作區預設 `idle_timeout_sec` 由 `300.0` 調為 `600.0` |
| `yscb/source/core/core/execution/daemon/service.py` | Modify | `_resolve_default_idle_ttl` 程式預設值調整為 `600.0` |
| `yscb/source/core/tests/test_metadata_packaging.py` | Modify | 同步 `config.project.json.tmpl` `idle_timeout_sec == 600.0` 斷言 |
| `yscb/config/core/config.project.json` | Modify | 母倉預設 `idle_timeout_sec` 調整為 `600.0` |
| `yscb/config/vscode-support/config.project.json` | New | 母倉 `vscode-support` 專案組態檔 |
| `yscb/config/agents-workflow/skills/dev-mod-vscode-support/SKILL.md` | New | 母倉被動攔截開發手冊 `dev-mod-vscode-support` |
| `yscb/config/agents-workflow/contribute.json` | Modify | 註冊 `dev-mod-vscode-support` 技能 |
| `yscb/config/agents-workflow/snippets/dev_mod_routing.md` | Modify | 新增 `yscb/source/vscode-support/` 強制攔截路由列 |
| `AGENTS.md` | Modify | 由 `aw release` 同步更新 `dev-mod-vscode-support` 路由列 |
| `.gitignore` | Modify | 納入 `dev-mod-vscode-support` 與 `vscode-support` 受管忽略條目 |
| `.vscode/settings.json` | Modify | 清除 1.x `_yscb_managed` 與舊 `./ys_codebase/` 路徑，由 2.0 `vscode sync` 乾淨接管 |
| `yscb.config.json` | Modify | 反映母倉安裝 `vscode-support@build` 與 `core@build` 更新 |
| `docs/core/reference.md` | Modify | 更新 `idle_timeout_sec` 預設值為 `600.0` |
| `docs/vscode-support/spec.md` | Modify | 補齊 Core Daemon 觀測契約與 `hidden_modules` 本機隱藏規格 |
| `docs/vscode-support/design.md` | Modify | 同步 2 面板、圖示物化順序、TS 管線與 VS Code Settings 風格 Config GUI 設計 |
| `docs/vscode-support/reference.md` | Modify | 補列 `VscodeSupportConfig.hidden_modules` 與 `MODULE_ID_PATTERN` |
| `plans/2026_12_26_1335_vscode_support_v2_migration/plan.md` | Modify | 掛載並追蹤 `sub_02_core_daemon_monitor_and_rollout` |
| `plans/2026_12_26_1335_vscode_support_v2_migration/sub_02_core_daemon_monitor_and_rollout/{plan.md,P01_requirements_spec.md,P02-05_auto.md,P06_test_plan.md,P07_walkthrough.md}` | New | `sub_02` 計畫帳本與全階段交付產物 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/vscode-support/{spec,design,reference}.md`、`docs/core/reference.md`（另實讀 `docs/README.md`、`docs/_project/GUIDE.md`、`docs/vscode-support/README.md` 確認免更） | 已更新 | `kdb docs check --strict --cold` 44 篇託管文檔 `0 errors / 0 warns` |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/vscode-support/DESIGN_NOTES.md`（已實讀核對） | 免更 | 無新增反直覺跨平台底層陷阱，既有 DN-01～DN-05 均維持有效 |
| **微觀 (Docstrings)** | `sdk.py`、`ext_synthesizer.py`、`offlineStore.ts`、`viewCoordinator.ts`、`service.py`、`yscb/source/vscode-support/{README.md,assets/config_guide.md}` | 已更新 | 公開契約 Docstring、Why-Driven 註解與隨包手冊已對齊，零工單編號 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(vscode-support): enhance Core Daemon monitoring, Config GUI, hidden_modules, and mother-repo rollout
```
