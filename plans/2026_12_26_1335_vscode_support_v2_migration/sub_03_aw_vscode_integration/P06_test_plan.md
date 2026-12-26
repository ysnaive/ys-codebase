# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（修改／新增） | 驗證 Core 狀態列 5 種狀態恆定輸出 `<icon> YSCB`（0px 零跳變）、`snap.state === "reloading"` 與 `CONNECTING + reloading` 精確判定 `RELOAD`/`RELOADING`，以及 `buildCliArgvFromTask` 展開位置引數與 `tasks.index.json` 路徑 | FR-01, FR-02, NFR-01 | `yscb/source/vscode-support/extension_src/test/extension.test.mjs`（`Core Daemon full telemetry nodes, status bar states...` & `Core CLI TaskOutcome unwrap, buildCliArgvFromTask...`） |
| **FT-02** | 單元測試（新增） | 驗證 `_serialize_action_spec` 由 `tasks.index.json` 匯出 `cli_command_path`、`cli_positional_fields`、`security_tier`、`interactive_tty`，驗證 `Modules & Config` 置底排序與貢獻視圖附帶 `when: "!yscb.hidden.<owner>"`，且 `hidden_modules` 零重載隔離與 Pylance 橋接維持不變 | FR-02, EC-04 | `yscb/source/vscode-support/tests/test_ext_synthesizer.py`（`test_action_spec_serializes_tasks_index_cli_metadata`、`test_synthesized_views_place_modules_config_last_and_attach_hidden_when`、`test_hidden_modules_export_and_stub_preservation`） |
| **FT-03** | 整合 E2E 測試（新增） | 驗證 `agents-workflow.vscode_plans_view` 三段文件結構拓撲（`Active Plan` 採版型 B 含日期前綴自動裁剪、`Parent:` 連結與同層真實檔案，`plan.md` 置頂且 `.md` 附 `preview=True`；`Other Open Plans` 摺疊純唯讀且零 `archived`；`Backlog & Queue` 中 `Roadmap` 附 `preview=True` 而 `Queue`/`TODO` 維持 `preview=False`）、離線快照落盤 `cache://agents-workflow/vscode_plans_view.json`、以及 `vscode_plan_diagnostics` 純唯讀零改檔與 `aw.todo` 導向 `aw.roadmap://TODO.md` | FR-02, FR-03, FR-04, EC-02, EC-03, NFR-03 | `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py`（`test_vscode_plans_view_diagnostics_readonly_and_offline_snapshot`） |
| **FT-04** | 單元測試（新增） | 驗證 `YSCB Console` 指令引號 Tokenizer（省略前綴與自動剝除 `yscb`、跳脫引號、非法輸入攔截）、`PerfLogTailer`（EOF 空白起點、UTF-8 CJK 跨塊分割、輪轉新檔與跳過 symlink）、`ConsolePidTracker` 自進程去重、`formatActivityRecord` ANSI 格式化與 `yscb.openConsole` 命令合成 | FR-05, NFR-01 | `yscb/source/vscode-support/extension_src/test/extension.test.mjs`（`YSCB Console tokenizer, EOF-seeded PerfLogTailer...`）與 `yscb/source/vscode-support/tests/test_ext_synthesizer.py`（`test_synthesized_extension_manifest_and_reverse_cleanup`） |
| **ET-01** | 邊界／異常測試（新增） | 驗證未安裝 `vscode-support` 時 `agents_workflow.vscode_dtos` 零 `ImportError` 切換回退 dataclass，且 `_safe_plan_file_uri` 攔截空字串、`..`、絕對路徑、反斜線並安全回退 `plan.md` | EC-01, EC-03, NFR-03 | `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py`（`test_vscode_dtos_headless_fallback_and_safe_plan_file_uri`） |
| **RT-01** | 靜態合規與 TS 建置回歸 | 驗證全倉 8 模組契約編譯、Host 隔離、無動態反射、`bundle_manifest.json` SHA-256 同步（`dist/extension.js = 70,964 B < 200 KiB`）與 TS 型別／測試全綠 | NFR-01, NFR-02 | `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm run build && npm test`；`python yscb.py dev check --all --strict` |
| **RT-02** | 子系統全量沙盒回歸 | 驗證 `vscode-support` 全量沙盒（`16/16`）與 `agents-workflow` 全量沙盒（前 4 檔 `33/33` + `test_plan_engine_and_backlog.py` `17/17`，合計 `50/50`）全綠，以及 `@build` 熱部署、`aw compile && aw release` 與 `vscode sync`（`views=1`）實機接軌 | FR-04, NFR-02 | `python yscb.py dev test vscode-support --all-scopes --no-check -j 2`；`python yscb.py dev test agents-workflow -k test_plan_engine_and_backlog --all-scopes --no-check`；`python yscb.py vscode sync` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `tsc --noEmit` 0 errors；`build.mjs` 產出 `dist/extension.js=78788B (sha256=23396791ea6d)`；`node --test` `9/9 PASS (578.5ms)` | 2026-12-26 17:31 |
| **FT-02** | Passed | `vscode-support` `test_ext_synthesizer.py` 新增與既有測試全綠（含 `17/17 PASS` 全量沙盒） | 2026-12-26 17:22 |
| **FT-03** | Passed | `test_vscode_plans_view_diagnostics_readonly_and_offline_snapshot` 通過：版型 B、日期前綴裁剪、零 `set_active`/動作按鈕、零 `archived`、離線快照落盤、純唯讀零改檔、`aw.todo` 導向 `TODO.md`、`IDLE`/`none` `O(1)` 回空全數通過 | 2026-12-26 17:11 |
| **FT-04** | Passed | `YSCB Console` Tokenizer / EOF `PerfLogTailer`（含 UTF-8 跨塊、輪轉、symlink 過濾）/ `ConsolePidTracker` / ANSI 格式化與 `yscb.openConsole` 命令合成全數通過 | 2026-12-26 17:22 |
| **ET-01** | Passed | `test_vscode_dtos_headless_fallback_and_safe_plan_file_uri` 通過：無 `vscode-support` 0 `ImportError`，非法路徑全數安全回退 `plan.md` | 2026-12-26 17:11 |
| **RT-01** | Passed | `dev check --all --strict` `8/8 PASS`（`agents-workflow` 29 files, `vscode-support` 13 files, 0 fails / 0 warns）；Pre-UX 盲眼靜態審查與開發者 UX 調整全數落地並重驗全綠 | 2026-12-26 17:21 |
| **RT-02** | Passed | `vscode-support` `17/17 PASS`；`agents-workflow` 全量（`50/50 PASS`）；雙模組 `@build` 熱部署、`aw compile && aw release`（`98 artifacts, 0 warnings`）與 `yscb vscode sync`（`extension_synced=True, sdks=6, schemas=14, views=1`）全綠 | 2026-12-26 17:22 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

> **強制二元標定**：嚴禁未獲開發者確認即代為勾選！獲開發者明確拍板後，始可勾選 `- [x]` 並於同行明確標註 `[測試通過]`（實機驗收無誤）或 `[跳過/免測]`（開發者明示免測，或引用母計畫預先批次授權條款）。

- [x] **UX-01**：於 VS Code 重載視窗（`Developer: Reload Window`）後實機驗證：① 底部狀態列恆定顯示 `<icon> YSCB`（0px 零跳變），執行 Reload 時 Hover 與收合標題精準顯示 `RELOAD` / `RELOADING`；② 側邊欄預設順序為 `Daemon & Runtime` → `Workflow & Plans` → `Modules & Config`（置底），`Workflow & Plans` 採版型 B 文件結構（日期前綴裁剪、`Active Plan` 直接列 `Parent:` + 檔案、`.md` 單擊開 Markdown Preview、`TODO.md`/`QUEUE.md` 開原始碼編輯器、無誤擊按鈕與底部膠囊）；③ `Problems` 面板顯示 `YSCB Active Plan Gates` 診斷（零副作用）；④ `Modules & Config` 眼睛圖示零重載隱藏／還原整個 `Workflow & Plans` foldout；⑤ 點擊 `Daemon & Runtime` 標題列終端圖示開啟 `YSCB Console`，初開空白、支援省略前綴輸入 `<mod> <cmd>`（如 `aw plan status`）、能即時無打斷印出 AI Agents／其他終端的 `yscb` 指令紀錄且支援 `:events` / `:help` / `clear`（含 `[HOT] ` / `[COLD]` 與 `[ SDK ]` 等寬對齊）[測試通過]
