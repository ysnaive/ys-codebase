# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（修改遷移） | 驗證移除廢棄 `buildDaemonRuntimeNodes`、`readRecentPerfLogs`、`ttlText/ttlPercent/uptimeSub` 與 `_allowNonExistent` 後，`buildDaemonDashboardPayload`、`PerfLogCache` 與 2 參 `resolveSandboxedUri` 覆蓋全量語意與安全邊界 | REV-01 | `yscb/source/vscode-support/extension_src/test/extension.test.mjs`（`Sandbox` / `Core Daemon full telemetry` / `DaemonRefreshTracker`） |
| **FT-02** | 整合防回歸（新增） | 驗證同行程 `ctx.spaces.list_files("/source")` 實證命中 typed fast-path（spy `DataclassCodec.encode_typed` 呼叫數 `== 0`）且回傳與無 `output_type` JSON 路徑語意等價 | REV-01 | `yscb/source/core/tests/test_surface_sdk.py`（`_inspect_same_ws` `f_typed_ok`） |
| **FT-03** | 單元測試（新增） | 驗證 `mergePerfTimings` 過濾 `--supervisor`/`--console` 及超長舊 `core.daemon.start` 記錄、按 `task_id` 聚合平均耗時並保留最新 `turn_id`/`source_uri`；驗證 `buildDaemonProfilingHtml` 常駐渲染 `Diagnostics & Locks`（含 `All clear` 與 `"lock"` SVG） | REV-02 | `yscb/source/vscode-support/extension_src/test/extension.test.mjs`（`REV-02 regressions: mergePerfTimings filters daemon supervisor lifetime & aggregates per task_id; Diagnostics & Locks always rendered`） |
| **ET-01** | 邊界與靜態合規 | 驗證 `core` / `vscode-support` / `gdrive-workspace` 全倉 10 模組靜態契約與 `bundle_manifest.json` 雜湊同步（`dist/extension.js = 135,226 B < 200 KiB`），且 `.vscode/settings.json` 通過 `vscode sync` 零漂移（`settings_updated=False`） | REV-01, REV-02 | `python yscb.py dev check --all --strict` & `python yscb.py vscode sync` |
| **RT-01** | 子系統回歸 | 執行 `core`、`vscode-support`（Python + TS）與 `gdrive-workspace` 預設軌道全量回歸（`-W error::ResourceWarning`） | REV-01, REV-02 | `python yscb.py dev test core -j 2`、`dev test vscode-support -j 2`、`dev test gdrive-workspace -j 2`、`npm run typecheck && npm run build && npm test` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 / FT-03** | Passed | `npm run typecheck && npm run build && npm test`: `[build] dist/extension.js=135226B sha256=91563bf83594 sources=9`；`ℹ tests 16 / ℹ pass 16 / ℹ fail 0 / ℹ duration_ms 923.9533` | 2026-12-28 04:46 |
| **ET-01** | Passed | `python yscb.py dev check --all --strict`: 10/10 PASS (`fails=0, warns=0`)；`python yscb.py vscode sync`: `[OK] vscode-support: settings_updated=False, extension_synced=True, sdks=8, schemas=17, views=2` | 2026-12-28 04:47 |
| **FT-02 / RT-01 (core)** | Passed | `[PASS] core (passed=113, failed=0, errors=0, skipped=0, 22868.5ms)` | 2026-12-28 04:47 |
| **RT-01 (vscode-support)** | Passed | `[PASS] vscode-support (passed=21, failed=0, errors=0, skipped=0, 5141.8ms)` | 2026-12-28 04:47 |
| **RT-01 (gdrive-workspace)** | Passed | `[PASS] gdrive-workspace (passed=28, failed=0, errors=0, skipped=0, 6820.0ms)` | 2026-12-28 04:47 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：`[跳過/免測]` 開發者已於本輪明確指示「改完驗證後直接完成 `code.p06` → `kdb.sync-docs` → `code.p07` → `aw.close` 歸檔並合併 `perf/vscode-gdrive-loop` 回 `core_v2`」；自動化 16/16 TS + 113/113 core + 21/21 vscode-support + 28/28 gdrive-workspace 全綠，Pre-UX 內聯核查確認零碎片檔、零空殼斷言、零歷史墓碑、生產碼零工單註解，且已熱部署 `@build` 與 `vscode sync`（VS Code 端待 Reload Window 即可呈現常駐 `Diagnostics & Locks` 與淨化後之 `Perf Timings`）。
