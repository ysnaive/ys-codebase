# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：AW-Coding 程式碼結構探索技能 (`ast` 2.0 漏斗與圖譜導引) 與研發節點織入  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於 Round 2 A/B 實測旁支深度檢討中發現，沙盒雖已安裝 `ast` 2.0，但 Agent 實際調用 `yscb ast` 次數為 **0 次**（仍以原生 `read_file` 重複翻讀大型源碼檔各 3 次），根因在於 `ast/contributes/agents-workflow.json` 僅注入 `HOW_TO_YSCB_MODULES`、未向 `AGENTS_SKILL_ROUTING` 註冊任何代碼探索技能或觸發路由。使用者拍板採 **方案 1（`aw-coding` 單點承責）**，排入當前傘計畫作為 `sub_10`。
- **核心目標**：
  1. **於 `agents-workflow-coding` 新增程式碼結構與符號圖譜探索 Skill**：
     - 覆蓋 L0 零鎖即時漏斗（`ast.outline`、`ast.slice_parts`）與 L1 全倉確定性圖譜查詢（`ast.query_nodes`、`ast.callers`、`ast.callees`、`ast.impact`、`ast.hierarchy`、`ast.refs`、`ast.traverse_edges`、`ast.status`）。
     - 透過 `sub_09` 新增之 `@{task}("ast.*", detail="cmd|usage")` 巨集渲染指令，享 `cli_prefix: "auto"` 入口推算與 `tasks.index.json` 編譯期防斷鏈；依賴鏈 `agents-workflow-coding` -> `agents-workflow` -> `ast` 為硬遞移，**無須包裹 `@{if.begin}(module="ast")`**。
     - 預留選配插槽（供未來 `knowledge-db` 2.0 以 `@{if.begin}(module="knowledge-db")` 或插槽疊加全文／語意檢索）。
  2. **注入 `AGENTS_SKILL_ROUTING` 形成原生工具調用前攔截**：
     - 於 `agents-workflow-coding/contributes/agents-workflow.json` 新增 `AGENTS_SKILL_ROUTING` 條件路由，規範 Agent 探索未知源碼結構、查閱大檔類別簽名／行號、切取符號部位、追蹤上下游呼叫與評估修改爆炸半徑前必須觸發該技能。
  3. **織入關鍵軟體研發節點與既有技能手冊**：
     - 掛載 `actions.*.refs.skills`：`code.P02`、`code.r_verify_api`、`code.r_impact`（令 `plan status`/`plan check` 推進提示主動帶出探索技能）。
     - 強化文檔指引：`code_p02_architecture.md`（破壞性簽名呼叫端與影響面盤點）、`code_research_guides.md`（`code.r_verify_api` 既有組件查重與 `code.r_impact` 爆炸半徑）、`code-optimizer/SKILL.md` 與 `diagnostic-matrix.md` / `exploration-and-delegation.md`（`ast find --min-lines`、`--orphans-only`、`ast callers`/`ast refs` 死代碼雙重查證）、以及 `NEW_PLAN_PREFLIGHT_CHECKS` / `WORKFLOW_DISCUSS_GUIDES`（軸一查重）。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 復用 `ast` 2.0 既有 12 支 CLI Task（`ast.outline`、`ast.slice_parts`、`ast.query_nodes`、`ast.callers`、`ast.callees`、`ast.impact`、`ast.hierarchy`、`ast.refs`、`ast.traverse_edges`、`ast.status`、`ast.sync`、`ast.clean`）與 `module://ast/tasks.index.json`。
  - 復用 `agents-workflow` 2.0 既有 `@{task}`、`@{skill}`、`@{locale}`、`@{slot}` 巨集與 `AGENTS_SKILL_ROUTING` 插槽。
  - 參考 1.x `knowledge-db-search/SKILL.md` 之三階段漏斗心智模型與符號定址踩坑提醒，但嚴格對齊 2.0 `ast` 實際參數語法（透過 `@{task}` 自動防漂移）。
- **邊界排除 (Explicitly Excluded)**：
  - **零觸碰 1.x 主線**（`ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py` / `AGENTS.md` / `.agents/**`）。
  - **嚴禁由 `ast` 自身向 `AGENTS_SKILL_ROUTING` 註冊路由**：保護未來純非軟體研發專案之 `agents-workflow` 零領域偏見微內核原則。
  - **`agents-workflow-coding` Python 源碼零 `yscb.ast.sdk` 匯入**：維持純 Markdown + `@{task}` 編譯期引用，不增加執行期 Python 耦合。
  - 不在此計畫提前實作 `knowledge-db` 2.0 語意搜尋本體（僅預留擴充插槽）。
- **架構影響範圍**：
  - `core_v2/yscb/source/agents-workflow-coding/`（新增技能目錄與 `SKILL.md`、更新 `contributes/agents-workflow.json`、`assets/references/**`、`assets/skills/code-optimizer/**`、`tests/test_aw_coding_gates_and_e2e.py`）
  - 選配（待確認 ②）：`core_v2/yscb/source/ast/assets/usage_guide.md`（遷移硬寫 `yscb ast ...` 至 `@{task}`，不動 `AGENTS_SKILL_ROUTING`）

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 單點歸屬 `agents-workflow-coding`（微內核零污染）**：程式碼探索技能與 `AGENTS_SKILL_ROUTING` 路由 100% 歸屬 `agents-workflow-coding`，絕不由 `ast` 直接注入 `AGENTS_SKILL_ROUTING`，避免 `agents-workflow` -> `ast` 硬依賴污染非軟體研發專案之 `AGENTS.md`。
- **[P00:DR-02] 免條件守衛直用 `@{task}("ast.*")` 與零執行期依賴**：因 `agents-workflow-coding` -> `agents-workflow` -> `ast` 具硬遞移依賴，所有 `aw-coding` 資產直接使用 `@{task}("ast.*")` 巨集（無須包 `@{if.begin}(module="ast")`），編譯期由 `tasks.index.json` 強驗證防斷鏈；Python 源碼維持零 `yscb.ast.sdk` 匯入。
- **[P00:DR-03] 預留 `knowledge-db` 2.0 疊加插槽**：新技能內建擴充插槽（如 `CODE_EXPLORATION_TOOLS` / `CODE_EXPLORATION_GUIDES`），未來 `knowledge-db` 2.0 進場時可直接以選配疊加全文／語意檢索（Stage 1），無須更名或重構既有技能路由。

---

## 3. 開放議題與確認紀錄

- [x] **確認 ①（新技能命名）**：拍板採 **方案 A `code-exploration`**（天然相容未來 `knowledge-db` 2.0 疊加，且不與 1.x `knowledge-db-search` 混淆）。
- [x] **確認 ②（`ast/assets/usage_guide.md` 遷移）**：拍板順手於本案一併遷移至 `@{task}("ast.*")`（僅注入 `HOW_TO_YSCB_MODULES`，不動 `AGENTS_SKILL_ROUTING`）。
- [x] **確認 ③（推進與驗證授權）**：拍板採 `Full Track` 並授權 `/auto` 連續推進至 `P06`（不須跑 `_ab_yslib_v2`，留待 Round 3 A/B 實測統一驗證）。
