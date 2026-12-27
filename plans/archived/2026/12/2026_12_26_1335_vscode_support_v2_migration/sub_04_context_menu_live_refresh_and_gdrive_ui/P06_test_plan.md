# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增） | 驗證 `ViewActionSpec` (`local_command`/`run_in_terminal`) 校驗、`ViewNode.resource_uri`/`resource_kind` 與 6 項通用 `yscb.node.*` `view/item/context` 合成 | FR-01, NFR-02 | `yscb/source/vscode-support/tests/test_ext_synthesizer.py::TestExtensionSynthesizerAndValidator.test_generic_resource_context_menus_and_local_action_spec` |
| **FT-02** | 單元測試（新增） | 驗證 `resolveNodeResource`、`buildNodeContextValue`、`statOfflineSnapshotKey` 離線快照變化偵測與 `RpcConnectionFsm` 啟動競態有界重試自癒 | FR-01, FR-03, EC-01, EC-02, NFR-01 | `yscb/source/vscode-support/extension_src/test/extension.test.mjs` (`Node resource context values, offline snapshot stat tracking, and RPC startup-race bounded retry`) |
| **FT-03** | 單元測試（新增／修改） | 驗證 `agents-workflow` `_plan_dir_actions` 依焦點／頂層／`CLOSED` 狀態精準掛載 `open_plan_*`/`set_active_plan`/`archive_plan` 與 `_encode_node` 離線快照序列化 | FR-02, EC-04 | `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py::TestWorkflowDagAndLedgerLogic.test_vscode_plan_dir_context_actions_and_encoding` |
| **FT-04** | 單元與整合測試（新增） | 驗證 `gdrive-workspace` 無頭回退、無 `state.db` 零建庫、`ViewHeaderCard` 2×2 KPI（Large Files 僅統計零 Warning）、純衝突 Problems 診斷、條件狀態列、離線快照與 `watch toggle` | FR-04, FR-05, EC-03, EC-04, NFR-01 | `yscb/source/gdrive-workspace/tests/test_watcher_and_cli.py::TestWatcherAndCli.test_vscode_providers_readonly_no_db_conflicts_stats_only_and_snapshots` |
| **FT-05** | 單元測試（新增） | 驗證 `DaemonRefreshTracker` 扣除擴充自發 RPC 防自循環、`webview/context` 合成、`buildWebviewContextAttrs`、`vscode.git` 變動檔排除 `aw.plans://`、`#XX Title Case` 與 `Dashboard` HTML CSP | FR-01, FR-02, FR-03, FR-05, NFR-02 | `extension.test.mjs` (`DaemonRefreshTracker...`)、`test_ext_synthesizer.py` (`test_generic_resource_context_menus_and_local_action_spec`)、`test_plan_engine_and_backlog.py` (`test_vscode_plan_dir_context_actions_and_encoding`) |
| **ET-01** | 邊界／安全測試（新增） | 驗證逃逸 symlink、機密黑名單 `.env` 攔截、非法 `ViewActionSpec`（缺或重複目標）拋 `ValueError` 與 `watch invalid_mode` 拋 `CONFIG_INVALID` | EC-01, EC-02, EC-03, EC-04 | 上述 `extension.test.mjs`、`test_ext_synthesizer.py` 與 `test_watcher_and_cli.py` 負向斷言 |
| **RT-01** | TS 編譯與全量回歸 | TS 型別檢查、`dist/extension.js`（`95,865 B < 200 KiB`）打包雜湊同步與 12 筆純 Node 測試 | NFR-02, NFR-03 | `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm run build && npm test` |
| **RT-02** | Python 預設軌道回歸與全倉合規 | 三受波及模組預設軌道全量回歸（`Logical + Contract`）與全倉 10 模組嚴格合規檢查 | NFR-02, NFR-03 | `python yscb.py dev test vscode-support -j 2 && python yscb.py dev test agents-workflow -j 2 && python yscb.py dev test gdrive-workspace -j 2 && python yscb.py dev check --all --strict` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `test_ext_synthesizer.py` 新增案例於 `dev test vscode-support -j 2` 實測通過（20/20 passed） | 2026-12-27 17:05 |
| **FT-02** | Passed | `npm test` 新增案例實測通過（12/12 pass, 256.9ms 啟動競態自癒通過） | 2026-12-27 17:05 |
| **FT-03** | Passed | `test_vscode_plan_dir_context_actions_and_encoding` 實測通過（1/1 pass, 1.8s；併入 `agents-workflow` 43/43） | 2026-12-27 17:11 |
| **FT-04** | Passed | `test_vscode_providers_readonly_no_db_conflicts_stats_only_and_snapshots` 實測通過（併入 `gdrive-workspace` 28/28） | 2026-12-27 17:55 |
| **FT-05** | Passed | `DaemonRefreshTracker`、`webview/context`、`Changed Files` 過濾、`#XX Title Case` 與 Dashboard CSP 全數通過（TS 13/13、`vscode-support` 20/20、`aw` 43/43） | 2026-12-27 17:55 |
| **ET-01** | Passed | 逃逸 symlink / `.env` 黑名單 / `ViewActionSpec` 非法組合 / `watch invalid_mode` 全數負向攔截通過 | 2026-12-27 17:55 |
| **RT-01** | Passed | `tsc --noEmit` 0 errors，`dist/extension.js=133847B`（`< 200 KiB`），`node --test` 13/13 pass | 2026-12-27 19:01 |
| **RT-02** | Passed | `core` 113/113、`vscode-support` 20/20、`agents-workflow` 43/43、`gdrive-workspace` 28/28、`dev check --all --strict` 10/10 PASS（0 fails, 0 warns） | 2026-12-27 19:01 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：Reload VS Code 視窗後驗收 `Daemon & Runtime` 精簡儀表板（Hero `PID:Port · UP` + 單排 `MEM`/`HEALTH` 含 `{n}T` + 常駐灰階 `IN-FLIGHT` 含全部背景任務與 450ms Hover 詳情 + 標題列懸停顯示按鈕）與獨立 `Daemon Profiling` 視圖，確認閒置零自循環刷新 `[測試通過]`
- [x] **UX-02**：驗收 `Workflow & Plans` 儀表板（`↑ Parent` 置頂、無色圓點 `#XX Title Case` 單行與 `step` 左緣垂直對齊、整卡點擊開 `plan.md`、攤平文件與 1px 細灰分隔線、去粗體摺疊群組 `Changed Files` 左鍵開 Git Diff、以及檔案／計畫／`Backlog & Queue` Promote/Remove 原生右鍵選單）`[測試通過]`
- [x] **UX-03**：驗收 `Google Drive Workspace` 定高儀表板（`branch` 與 `WATCH ON ●` 同行、`Root ... · MM-DD HH:MM UTC` 單行不折行、2×2 KPI、Large Files 僅統計零 Warning、純衝突條與標題列 4 顆操作按鈕）`[測試通過]`
