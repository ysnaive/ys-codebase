# 需求規格書 (Requirements Specification)

> **建立日期**：2026-12-26  
> **上游討論**：對話收斂（修正 Core Daemon 狀態列 `0px` 零跳變與 `RELOAD` 狀態，並以分散式最小精簡設計完成 `agents-workflow` 對接 `vscode-support`：`Workflow & Plans` 唯讀導覽樹＋`set_active`＋`Problems` 門禁診斷，不加狀態列膠囊、不加 AI 工作流轉態誤擊按鈕）  
> **計畫帳本**：[plan.md](./plan.md)  

> **追溯契約**：本規格書宣告之所有活躍 `FR-XX`、`EC-XX`、`NFR-XX` 編號將於 `code.p04` 與 `code.p06` 接受 `python yscb.py aw plan check` 自動化 1:1 需求追溯核驗；已廢棄條目請以刪除線 `~~FR-XX~~` 標記而非直接刪號重編。

---

## 1. 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應決策 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | Core 狀態列 0px 零跳變與 `RELOAD` 修正 | 修改 `vscode-support`（`viewCoordinator.ts` / `extension.ts`）：底部狀態列文字固定恆為 `YSCB`（僅切換前方圖示與警示底色：`$(pulse) YSCB`、`$(sync~spin) YSCB`、`$(circle-slash) YSCB`、`$(warning) YSCB`、`$(debug-pause) YSCB`），徹底消除寬度跳變；將 `snap.state === "reloading"` 納入 `RELOAD` 判定、重載完成前不於 `rpc.onStateChange` 提前清除 `busyAction`，使 Hover 卡片與收合標題於 Reload 期間精確顯示 `RELOAD` / `RELOADING`。 | P0 | [P01:DR-01] |
| **FR-02** | `agents-workflow` 側邊欄 `Workflow & Plans` 視圖 | 於 `yscb/source/agents-workflow/` 新增 `manifest.json` `"optional"` 軟依賴 `vscode-support >= 2.0.0.0`、私有回退 DTO `agents_workflow/vscode_dtos.py`、`contributes/vscode-support.json`（僅宣告 `views.plans` 與 `diagnostics.active_plan_gates`，**明確不宣告 `status_bar`**）及唯讀 `SAFE` provider `@task` `agents-workflow.vscode_plans_view`（`cli=None`, `DispatchMode.HYBRID`, 無寫鎖）。於 `ViewNodeCommand` 增補 `preview: bool = False`（供 VS Code 對 `.md` 呼叫原生 `markdown.showPreview`）。樹狀節點採**文件結構導覽**（計畫資料夾列右側摘要呈現當前前沿 step、點擊僅展開／收合；展開列該目錄真實檔案 `plan.md` 置頂與 `sub_XX` 子計畫，`.md` 單擊開 Markdown Preview）：① `Active Plan`（置頂展開）；② `Other Open Plans`（預設摺疊，絕不含 `aw.archived://`）；③ `Backlog & Queue`（僅有項目時出現，`Roadmap` 開 Preview，`QUEUE.md`/`TODO.md` 開原始碼編輯器支援跳行）。明確不包含 `set_active` / `plan_check` / `plan_resume` / `plan_archive` / `plan_new` 動作按鈕；側邊欄視圖排序預設將 `Modules & Config` 置底（`Daemon & Runtime` → 貢獻模組視圖 → `Modules & Config`）。 | P0 | [P01:DR-02] |
| **FR-03** | `agents-workflow` 原生 `Problems` 門禁診斷 | 於 `contributes/vscode-support.json` 宣告 `diagnostics.active_plan_gates`（`title: "YSCB Active Plan Gates"`），實作唯讀 `SAFE` provider `@task` `agents-workflow.vscode_plan_diagnostics`（`cli=None`, `DispatchMode.HYBRID`, 無副作用）：僅針對當前聚焦之 Active Plan 前沿步階執行唯讀門禁檢核（嚴禁改寫 `plan.md` 或推進步階），將失敗／警告問題映射為 `WorkspaceDiagnosticItem` 指向 `aw.plans://<plan>/<file>` 與行號；無 Active Plan 或計畫已處 `IDLE`/`CLOSED` 時 `O(1)` 回傳空清單 `items=()`。 | P0 | [P01:DR-03] |
| **FR-04** | 離線快照同步與母倉實機接軌 | `agents-workflow` 計畫與待辦變更完成時（`plan_set_active`、`plan_new`、`plan_add`、`plan_insert`、`plan_check`、`plan_override`、`plan_resume`、`plan_archive`、`todo_*`、`queue_*`、`roadmap_promote`）刷新離線快照 `cache://agents-workflow/vscode_plans_view.json` 供休眠零喚醒讀取；完成 `vscode-support@build` 與 `agents-workflow@build` 熱部署、`aw compile && aw release` 與母倉 `yscb vscode sync`（驗證 `views=1` 且 `yscb.contrib.agents-workflow.plans` 與 `diagnostics` 合成到位）。 | P0 | [P01:DR-02] |
| **FR-05** | `YSCB Console & Live Activity Stream`（方案 A） | 於 `vscode-support` 實作單例 `vscode.Pseudoterminal`（`yscb.openConsole`，掛載於 `Daemon & Runtime` 標題列與 Command Palette）：① 初開維持空白從 EOF 增量 tail `cache://logs/perf/*.jsonl`（零改 `core`、零 Daemon Idle TTL 污染、休眠亦涵蓋 `--cold`），即時印出其他進程（AI Agents／其他終端）的 ANSI 彩色指令紀錄且不打斷輸入行；② 支援省略前綴直接輸入 `<mod> <cmd>`（如 `aw plan status`、`ast grep "foo"`；亦相容剝除前導 `yscb`），經安全引號 Tokenizer + `spawn(..., { shell: false })` 以淨化 Human 環境即時串流輸出並自動過濾本 Console 自身 `pid` 防重複回顯；③ 支援 `↑/↓` 歷史、`Ctrl+C`、`Ctrl+L`/`clear`、`:help` 與 `:events`（預設隱藏 `[EVENT]` 背景事件）；方案 B 另存提案至 `plans/roadmap/vscode_daemon_live_stream.md`。 | P1 | [P01:DR-04] |

---

## 2. 邊界與異常情況 (Edge Cases & Failure Modes)

> **防禦原則**：逐條界定非法輸入、空值、併發／中斷或外部依賴失效之確定性錯誤碼與恢復行為，嚴禁以靜默回傳空值掩蓋異常。

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 未安裝 `vscode-support` 之純無頭環境下啟動 `agents-workflow` 或呼叫其 `vscode_*` provider 任務 | `agents_workflow/vscode_dtos.py` 透過 `try/except ImportError` 無縫切換為結構等價之回退 frozen dataclass，0 `ImportError` 且完整通過 `DataclassCodec` 序列化；`sdk.py` 嚴禁匯入 `yscb.vscode_support.sdk`。 |
| **EC-02** | 工作區無任何計畫、無 Active Plan、計畫處 `IDLE`/`CLOSED`，或 `QUEUE.md`/`TODO.md`/`roadmap` 全空 | `vscode_plans_view` 回傳友善 `empty_message` 且不渲染空 `Backlog & Queue` 群組；`vscode_plan_diagnostics` 立即 `O(1)` 回傳 `items=()` 不掃描歷史計畫。 |
| **EC-03** | 前沿門禁診斷問題缺少 `file` 或 `line`，或聚焦對象為巢狀子計畫（`<parent>/sub_NN_<slug>`） | 缺 `file` 時安全回退至該計畫之 `aw.plans://<plan_rel>/plan.md`、`line=max(1, issue.line or 1)`；巢狀子計畫路徑正確拼接至 `aw.plans://`；檢核過程絕不改動磁碟檔案或觸發 `prepare` 副作用。 |
| **EC-04** | 開發者將 `"agents-workflow"` 列入 `vscode-support.hidden_modules`（或透過 `Modules & Config` 行內眼睛按鈕切換） | 經 `views[].when: "!yscb.hidden.<owner>"` 與 `setContext` 零重載徹底隱藏 `Workflow & Plans` 摺疊面板（foldout）、清空 `YSCB Active Plan Gates` 診斷並暫停其背景輪詢，同時 100% 保留 `yscb.agents_workflow.sdk` Pylance 橋接。 |

---

## 3. 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 效能與零喚醒 | `vscode_plans_view` 與 `vscode_plan_diagnostics` 皆不持排他寫鎖且經 `priority="background"` 調用 0 次刷新 Daemon Idle TTL；`watch_globs` 精準限定計畫／待辦與快取檔，不監聽全工作區 `**/*`；`dist/extension.js < 200 KiB`。 |
| **NFR-02** | 品質與測試門檻 | `agents-workflow` 源碼維持零 `pathlib.Path`/`os.path`/`os.environ` 隔離、`contributes/vscode-support.json` 通過 `CONTRIB_ID_PATTERN` 與 Schema 檢核；TS 測試、`dev check --all --strict`、`dev test vscode-support --all-scopes -j 2`、`dev test agents-workflow -j 2`、`aw compile` 與 `kdb docs check --strict` 全綠。 |
| **NFR-03** | 分散邊界與零硬耦合 | 不改動 `agents-workflow-coding`（不另開面板）、不引入 `agents-workflow` 對 `vscode-support` 或 `knowledge-db` 之硬依賴，不預先修改 `dev` / `knowledge-db` / `ast` / `gdrive-support`。 |

- **既有知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)**：已查閱 `dev-mod-aw`（`aw.*` 統一協定、`ctx.vfs` 禁 `pathlib`/`os.path`、`dev manifest dep` 唯讀鎖、先 `@build` 熱部署再 `aw compile/release`）與 `dev-mod-vscode-support`（雙半部 `bundle_manifest.json` 雜湊、`CONTRIB_ID_PATTERN` 禁連字號、零 TTL 污染與 `hidden_modules` 隔離）。
