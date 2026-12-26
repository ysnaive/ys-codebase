# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：
  1. **Core 狀態列 0px 零跳變與 `RELOAD` 修正（`vscode-support`）**：狀態列文字固定恆為 `<icon> YSCB`（僅切換前方圖示與底色），將 `snap.state === "reloading"` 納入 `RELOAD` 判定並保留 `rpc.onStateChange` 期間之 `reloading` 狀態；側邊欄排序改為 `Daemon & Runtime` → 貢獻視圖 → `Modules & Config`（置底）；所有貢獻視圖掛載 `when: "!yscb.hidden.<owner>"` 由 `setContext` 零重載徹底隱藏／還原整個 foldout；`ViewNodeCommand` 新增選配 `preview: bool = False` 支援原生 `markdown.showPreview`；`ext_synthesizer.py` 由 `tasks.index.json` 補全 `ViewActionSpec` CLI/安全元資料。
  2. **`agents-workflow` 軟依賴 VS Code 整合**：新增 `"optional"` 依賴 `vscode-support >= 2.0.0.0`、無頭安全回退 DTO（`vscode_dtos.py`）、純唯讀文件結構 `Workflow & Plans` 視圖（日期前綴裁剪、版型 B `Active Plan` 含 `Parent:` 連結與同層檔案、`.md` 開 Markdown Preview、`Other Open Plans` 排除 `aw.archived://`、`Backlog & Queue` 內 `Roadmap` 開 Preview 與 `TODO.md`/`QUEUE.md` 開原始碼編輯器）、純唯讀單前沿 `YSCB Active Plan Gates` 診斷（含 `aw.todo` 導向 `TODO.md`）與全路徑離線快照 `cache://agents-workflow/vscode_plans_view.json` 同步。
  3. **`YSCB Console & Live Activity Stream`（方案 A）與方案 B 路線圖**：實作單例 `vscode.Pseudoterminal`（`yscb.openConsole`），初開空白從 EOF 增量 tail `cache://logs/perf/*.jsonl`（零改 `core`、零 Idle TTL 污染），以 ANSI 等寬欄位（`[AGENT]`/`[HUMAN]`/`[EVENT]`/`[ SDK ]`、`[HOT] `/`[COLD]`）即時印出跨進程指令而不打斷輸入，並支援省略前綴輸入 `<mod> <cmd>`、自進程 `pid` 去重與 `:events`/`:help`/`clear`；方案 B 提案落檔於 `plans/roadmap/vscode_daemon_live_stream.md`。
- **關鍵設計取捨**：維持 `agents-workflow` 純無頭零硬依賴隔離（`sdk.py` 零匯入 `vscode-support`）、`Workflow & Plans` 100% 純唯讀不掛任何 AI 轉態或 `status_bar` 膠囊、`YSCB Console` 零 `node-pty` 原生依賴守住純 JS 單檔 `< 200 KiB`（`78,788 B`）。
- **驗證成果摘要**：Pre-UX 盲眼靜態審查 2 項 Must-Fix + 3 項 Nice-to-Have 全數落地；TS `9/9 PASS`、`dev check --all --strict` `8/8 PASS`、`vscode-support` `17/17 PASS`、`agents-workflow` `50/50 PASS`、`kdb docs check --strict --cold` 零錯零警告；開發者多輪實機 UX 驗收 `[測試通過]`。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/vscode-support/sdk.py` | Modify | `ViewNodeCommand` 新增選配 `preview: bool = False` |
| `yscb/source/vscode-support/vscode_support/ext_synthesizer.py` | Modify | `Modules & Config` 置底、`when: "!yscb.hidden.<owner>"`、`tasks.index.json` 動作元資料與 `yscb.openConsole` 命令合成 |
| `yscb/source/vscode-support/extension_src/src/activityConsole.ts` | New | 純 Node.js 引號 Tokenizer、EOF `PerfLogTailer`、`ConsolePidTracker` 與等寬 ANSI 活動格式化 |
| `yscb/source/vscode-support/extension_src/src/{types,safetyRouter,viewCoordinator,extension}.ts` | Modify | 0px 固定 `YSCB` 狀態列與 `RELOAD` 修復、`setContext` 隱藏 foldout、Markdown Preview、單例 `YSCB Console` 與線上 `SAFE` RPC 動作 |
| `yscb/source/vscode-support/extension_src/build.mjs` | Modify | 納入 `activityConsole.ts` 至 `--test-modules` 測試編譯清單 |
| `yscb/source/vscode-support/assets/extension/{dist/extension.js,bundle_manifest.json}` | Modify | 重建單檔 bundle（`78,788 B < 200 KiB`）與 SHA-256 清單 |
| `yscb/source/vscode-support/{extension_src/test/extension.test.mjs,tests/test_ext_synthesizer.py}` | Modify | 補齊 0px 狀態列、`RELOAD`、`YSCB Console`、`tasks.index.json` 元資料、置底排序與 `when` 測試 |
| `yscb/source/agents-workflow/manifest.json` | Modify | 經 `dev manifest dep` 新增 `"optional"` 依賴 `vscode-support >= 2.0.0.0` |
| `yscb/source/agents-workflow/agents_workflow/{vscode_dtos,vscode_providers}.py` | New | 無頭安全回退 DTO、版型 B 文件結構視圖、純唯讀前沿診斷與離線快照同步 |
| `yscb/source/agents-workflow/{module_entry.py,agents_workflow/plan_engine.py,agents_workflow/backlog.py}` | Modify | 註冊 `vscode_plans_view`/`vscode_plan_diagnostics` 任務並於計畫與儲備變更掛鉤離線快照刷新 |
| `yscb/source/agents-workflow/contributes/vscode-support.json` | New | 宣告 `views.plans` 與 `diagnostics.active_plan_gates`（無 `status_bar`、無動作按鈕） |
| `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py` | Modify | 補齊無頭回退 DTO、路徑防穿越、版型 B 視圖、Preview 旗標、純唯讀診斷與離線快照測試 |
| `plans/roadmap/vscode_daemon_live_stream.md` | New | 方案 B（Core Daemon 即時活動串流推播）長期路線圖提案 |
| `docs/vscode-support/{spec,design,reference}.md`、`docs/agents-workflow/{spec,reference}.md`、`yscb/source/{vscode-support,agents-workflow}/README.md` | Modify | 雙層知識庫與隨包用戶手冊對齊最終實作現況 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/vscode-support/{spec,design,reference}.md`、`docs/agents-workflow/{spec,reference}.md` | 已更新 | 已實讀正文並對齊 0px 狀態列、`YSCB Console`、`hidden_modules` `when` 隱藏、`ViewNodeCommand.preview` 與 `agents-workflow` VS Code 貢獻契約；`kdb docs check --strict --cold` 零錯誤零警告 |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/vscode-support/DESIGN_NOTES.md`、`docs/agents-workflow/DESIGN_NOTES.md` | 免更 | 無新增反直覺架構妥協 |
| **微觀 (Docstrings & 隨包 README)** | `vscode_dtos.py`、`vscode_providers.py`、`ext_synthesizer.py`、`activityConsole.ts`、`yscb/source/{vscode-support,agents-workflow}/README.md` | 已更新 | 公開 API Docstrings 與隨包用戶文檔已對齊現況，零工單編號殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(vscode-support,agents-workflow): add Workflow & Plans view, YSCB Console, and 0px status bar
```
