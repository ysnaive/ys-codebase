# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

> **填表準則**：`FT-XX`/`ET-XX` 對應實際新增或修改之測試檔案與測試方法名；`RT-XX` 對應子系統全量回歸與全倉合規門禁指令。

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增） | 驗證 `buildDaemonRuntimeNodes` 完整投影小寫 `"ready"` 狀態、`uptime_sec`、`degraded_modules`、`quiesce_state`、`active_locks`、`recent_background_errors`、`in_flight_tasks` 與 `WorkerProcessSnapshot`（`group`/`alive`/`peak_rss_mb`/`recycle_count`） | FR-01, EC-03 | `yscb/source/vscode-support/extension_src/test/extension.test.mjs` (`Core Daemon full telemetry nodes, status bar states, latest log discovery, and hidden_modules suspension`) |
| **FT-02** | 單元測試（新增） | 驗證 `buildDaemonStatusBarState` 覆蓋 `SLEEPING`/`CONNECTING`/`STOPPING`/`ONLINE`（`normal`/`warning`/`error`、`TTL exempt`、降級與背景錯誤告警）且不自動喚醒 | FR-02, EC-01, NFR-01 | `yscb/source/vscode-support/extension_src/test/extension.test.mjs` (`Core Daemon full telemetry nodes, status bar states, latest log discovery, and hidden_modules suspension`) |
| **FT-03** | 單元測試（新增） | 驗證 `findLatestLogUri` 選取最新一般 `.jsonl` 並略過 symlink、`readRecentPerfLogs` 附帶 `source_uri`、以及 `resolveSandboxedUri` 允許 `cache://logs/daemon/*` 並拒絕 `cache://daemon/daemon.json` | FR-03, EC-01 | `yscb/source/vscode-support/extension_src/test/extension.test.mjs` (`Core Daemon full telemetry nodes, status bar states, latest log discovery, and hidden_modules suspension`) |
| **FT-04** | 整合與單元測試（擴充） | 驗證 `VscodeSupportConfig.hidden_modules` 去重排序與非法 ID 拒絕、`yscb-workspace.json` 輸出且 `package_json_sha256` 零變動、`view/item/context` `act:hide_module`/`act:unhide_module` 規則、Pylance `typings/yscb/*/sdk.py` 不受影響，及 `RefreshCoordinator.setSuspended` 與 `computeNextHiddenModules` | FR-04, EC-02 | `yscb/source/vscode-support/tests/test_ext_synthesizer.py` (`test_contrib_identifier_and_duplicate_action_rejection`, `test_synthesized_extension_manifest_and_reverse_cleanup`) + `extension.test.mjs` |
| **FT-05** | 結構編譯與實機驗證 | 驗證 `dev-mod-vscode-support` 技能編譯發布零警告並注入 `AGENTS.md`；驗證母倉安裝 `vscode-support@build`、清理 1.x `.vscode/settings.json` 後 `vscode sync` 雙次冪等（`settings_updated=False`）與 `vscode status` 零漂移 | FR-05, FR-06, EC-04, NFR-03 | `python yscb.py aw compile && python yscb.py aw release` + `python yscb.py vscode sync && python yscb.py vscode sync --json && python yscb.py vscode status --json` |
| **RT-01** | TS 建置與全量測試 | 驗證 TypeScript 零型別錯誤、單檔 bundle `< 200 KiB`、SHA-256 清單同步與全部 8 條 Node.js 測試通過 | NFR-01, NFR-02 | `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm run build && npm test` |
| **RT-02** | Python 全軌道沙盒回歸 | 驗證 `vscode-support` Logical + Contract + E2E 全量回歸與 `test_bundle_sync.py` 全綠（強制 `-W error::ResourceWarning`） | NFR-01, NFR-02 | `python yscb.py dev test vscode-support --all-scopes --no-check -j 2` |
| **RT-03** | 全倉憲法與文檔檢核 | 驗證全倉 8 模組 `dev check --all --strict` 與 `kdb docs check --strict --cold` 皆 0 Error / 0 Warning | NFR-02, NFR-03 | `python yscb.py dev check --all --strict && python yscb.py kdb docs check --strict --cold` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

> **實測鐵律**：以下均為本次實機執行之真實輸出紀錄（含 Pre-UX 盲審修正後之最終重跑）。

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 ~ FT-03, RT-01** | Passed | `tsc --noEmit` 0 errors；`dist/extension.js=69227B (<200KiB, sha256=1ddf9018c9f4, sources=7)`；Node.js `tests=8, pass=8, fail=0 (572ms)`（含防 Hover 閃爍 Tooltip 穩定性、收合限定標題與 YS SVG 更新） | 2026-12-26 15:36 |
| **FT-04, RT-02** | Passed | `dev test vscode-support --all-scopes --no-check -j 2`: `passed=15, failed=0, errors=0, skipped=0 (17739.8ms)`；`core` `test_daemon_shell_and_controls` `1/1 PASS (7.5s)` | 2026-12-26 15:36 |
| **RT-03** | Passed | `dev check --all --strict`: 8/8 PASS（`vscode-support` files=13, fails=0, warns=0）；`kdb docs check --strict --cold`: 44 managed docs, errors=0, warns=0 | 2026-12-26 15:09 |
| **FT-05** | Passed | `aw compile && aw release`: `artifacts=98, skills=35, warnings=0`；`core@build` + `vscode-support@build` 熱部署完成；`vscode sync` 冪等 `settings_updated=False, extension_synced=True, sdks=6, schemas=14`；線上 Daemon `Idle TTL: 599.3s` | 2026-12-26 15:11 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

> **強制二元標定**：獲開發者明確拍板後，始可勾選 `- [x]` 並標註 `[測試通過]` 或 `[跳過/免測]`。

- [x] **UX-01**：於本機 VS Code 開啟本工作區並安裝本地工作區擴充 `yscb-vscode`（`.vscode/extensions/yscb-vscode/`），確認 Activity Bar 出現 YS 圖示與 `Daemon & Runtime`、`Modules & Config` 面板 `[測試通過]`
- [x] **UX-02**：實測 Core Daemon 監測體驗：確認定寬單一底部狀態列膠囊（`READY`/`RUNNING`/`RELOAD`/`OFFLINE`＋防閃爍 Hover 詳情與快捷操作＋點擊直開 Panel）、收合態標題摘要、`Daemon & Runtime` 精簡全遙測與日誌直開、以及 `600s` 預設 TTL `[測試通過]`
- [x] **UX-03**：實測 `Modules & Config` 面板 VS Code Settings 風格雙層 Config GUI、`hidden_modules` 0ms 樂觀切換與 Pylance 補全 `[測試通過]`
