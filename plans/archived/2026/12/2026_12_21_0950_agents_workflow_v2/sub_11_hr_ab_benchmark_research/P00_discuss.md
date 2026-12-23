# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Round 3 單一基線真實歷史重演 A/B Test (`sub_09` `@{task}` + `sub_10` `/code-exploration` 雙軸驗證)  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Research  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於 `sub_09`（編譯期 `@{task}` 巨集＋`cli_prefix: "auto"`）與 `sub_10`（`aw-coding` 的 `/code-exploration` AST 2.0 探索路由與研發節點織入）落地後，執行 Round 3「單一基線真實歷史提交重演 A/B Test」，以真實高耦合案例客觀量化評估 AW 1.x vs AW 2.0 的品質軸（Ground-Truth 100 分尺）與效率軸（Token / 輪次 / `yscb ast` 實質使用率）。
- **核心目標**：
  1. **`R01`（環境建置、實驗設計與跑測題本）**：將已定稿並核驗零未來洩漏之 `yslib.net @ ac8feec7f3` 單一基線三題連續跑法（`HR-1` / `HR-2` / `HR-3`）、三份脫敏單發 Prompt、各自 100 分客觀 Ground-Truth 評分尺與雙沙盒預熱基線正式落檔為 `R01_hr_benchmark_design_and_rubrics.md`。
  2. **`R02`（實測結果與雙軸分析結論）**：待使用者於 `_ab_hr_yslib_v1` / `_ab_hr_yslib_v2` 跑完 6 場並回傳 `transcript.jsonl` 路徑後，完成品質軸＋效率軸深度剖析、歸因與出口裁決落檔為 `R02_hr_ab_benchmark_results.md`。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 延續 `sub_08_ab_benchmark_research` 的 `transcript.jsonl` 量化提取範式與同源專案 `yslib.net`，升級為對照真實歷史黃金提交的 Ground-Truth 評分尺以杜絕「少讀檔省 Token 卻漏掉真坑」的假性勝出。
- **邊界排除 (Explicitly Excluded)**：
  - 本調研計畫不直接修改任何 `ys_codebase` 1.x 主線或 `core_v2/` 生產源碼（若 `R02` 揭露新缺陷再依三出口另立子計畫或待辦）。
  - 雙沙盒皆不安裝 `knowledge-db`，嚴格對照 AW 1.x vs AW 2.0（含內建硬依賴 `ast` 2.0）純工作流＋靜態結構探索之實戰效能。
- **架構影響範圍**：
  - `plans/2026_12_21_0950_agents_workflow_v2/sub_11_hr_ab_benchmark_research/`（`P00_discuss.md`、`R01_hr_benchmark_design_and_rubrics.md`、待補 `R02_hr_ab_benchmark_results.md`、`changelog.md`）
  - 隔離實測沙盒：`/workspace/_ab_hr_yslib_v1`、`/workspace/_ab_hr_yslib_v2`

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 單一歷史基線零重置三連測**：全三題鎖定 `yslib.net @ ac8feec7f3`（2026-12-04），依序執行 `HR-1`（純調研 0 改碼）→ `HR-2`（設計止於 `P04` 0 改碼）→ `HR-3`（61 檔 `/auto` 至 `P06`），前兩題零污染源碼樹且順帶驗證多計畫並存下的 `active_plan` 焦點切換。
- **[P00:DR-02] 品質 × 效率雙軸客觀對照**：品質軸以三筆真實歷史封存提交（`8127a37d`、`08638a3a`、`9515ed6e`）提煉之 100 分 Ground-Truth 評分尺逐條計分；效率軸以 6 份 `transcript.jsonl` 量化 `Turns`、`Input/Cache/Output Tokens`、`yscb aw` CLI 命中率、`yscb ast` 實質使用次數與重複讀檔率。
- **[P00:DR-03] 兩階段調研落檔分工**：`R01` 固化環境、題本與評分尺；`R02` 待 6 場實測回傳後補齊實證數據與三出口裁決再將 `sub_11` 標記 `Concluded` 結案。

---

## 3. 開放議題與確認紀錄

- [x] **確認 ①**：單一基線 `ac8feec7f3` 三題順序（`HR-1` → `HR-2` → `HR-3`）、脫敏 Prompt 與 100 分評分尺已於旁支核驗零未來洩漏並定稿。
- [x] **確認 ②**：雙沙盒 `_ab_hr_yslib_v1` 與 `_ab_hr_yslib_v2`（已同步吃到 `sub_09` `@{task}` 與 `sub_10` `/code-exploration`）已預熱就緒，可隨時啟動 6 場實測並回傳 `transcript.jsonl` 轉入 `R02`。
