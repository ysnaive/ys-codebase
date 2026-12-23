---
name: plan
description: 編排、初始化與推進第零公理計畫（Plan × Step × Workflow），維護 plans/ 目錄與 plan.md 單一前沿帳本。觸發情境：開立新任務、規劃或調整計畫步階、推進前沿產物、執行調研／修訂／結案或操作 yscb aw plan 指令時。
---

# 計畫編排與執行引擎中樞 (Plan)

本技能為第零公理工作流之唯一核心入口，統管計畫容器決策、工作流選型、`plan.md` 單一前沿推進、模板真理與極簡狀態卡交付。

## 1. 核心心智模型：`Plan × Step × Workflow × Wire`

- **Plan（執行計畫容器）**：位於 `@{path}("workflow.plans://")` 之獨立目錄，以 `plan.md` 為唯一真理帳本（`## 1. Timeline` 相對連結步階序列 + `## 2. Changelog` 審計表；`--model` 一律填入當輪平台明確宣告模型，無宣告填 `Unknown`）。計畫具 **`ACTIVE`**（有 `[/]` 前沿）、**`PAUSED`**（停駐於 `aw.handoff`）、**`IDLE`**（既有步階全數 `[x]`/`[-]`，待追加步階或掛入 `aw.close`）、**`CLOSED`**（`aw.close` 通過，可歸檔至 `@{path}("workflow.archived://")`）狀態；大型任務透過 `aw.sub-plan@<slug>#<NN>` 拆分 `sub_<NN>_<slug>/plan.md`，**最多兩層嚴禁三層嵌套**。
- **Step（原子步階）**：格式 `<step-id>[@<param>][#<key>]`，帳本強制維持單一活躍前沿 `[/]`，由 `prepare` 自動腳手架與 `gates` 門禁驗證推進（`[ ]` 待執行、`[/]` 當前前沿、`[x]` 驗過、`[-]` 授權跳過）。
- **Workflow（標準工作流）**：具名步階鏈，展開時自動廣播 `@<param>` 至相容子步階。
- **Wire（自動織入）**：跨模組宣告之自動插樁節點，於展開 Workflow 或 Step 時按拓撲依賴自動織入，無須人工手記。

## 2. Step 1 容器決策（防呆核心）

```markdown
plan 容器決策與立項檢核表：
- [ ] 1. 先執行 `@{task}("agents-workflow.plan_status")` 盤點現有未歸檔計畫與活躍焦點
- [ ] 2. 判定「原地延續 vs. 新建容器 vs. 先對話收斂」，確認無重複立項
- [ ] 3. 僅掛起手探索 Step（`aw.discuss@init` 或調研 Workflow），嚴禁預掛未拍板交付流或 `aw.close`
- [ ] 4. 輸出極簡狀態卡並立即 End Turn 等待確認
```

- **同主題原地延續**：若目標屬同一未歸檔計畫（含 `IDLE` 計畫），或已由 `roadmap promote` / `todo promote` 建好容器（含 `roadmap.md` 或 `aw.todo#TODO-XX`），**一律執行 `@{task}("agents-workflow.plan_set_active", detail="usage")` + `@{task}("agents-workflow.plan_add")` / `insert` 原地延續**，嚴禁另建重複時間戳目錄。
- **新建容器**：僅對全新獨立主題（或原主題已歸檔）執行 `@{task}("agents-workflow.plan_new", detail="usage")`（帶 `--model`）；需落檔之具體立項討論一律寫入計畫目錄 `discuss_init.md`，嚴禁寫入 IDE 私有暫存目錄。
- **寬泛需求先收斂**：需求極度抽象（如「優化一下」）時先於對話反問收斂，不急建空容器。
- **禁止提前預掛**：需求與方案尚未拍板前，**只掛起手探索 Step**（如 `aw.discuss` 或調研 Workflow），**嚴禁**預掛尚未拍板的後續交付 Workflow 或 `aw.close`！

@{slot}("PLAN_PREFLIGHT_CHECKS")

## 3. 已註冊工作流與獨立步階目錄

@{aw.workflows_catalog}()

@{slot}("PLAN_SELECTION_HINTS")

## 4. 核心 CLI 閉環與 JIT 手冊導航

- **狀態與焦點**：`@{task}("agents-workflow.plan_status")`、`@{task}("agents-workflow.plan_current")`、`@{task}("agents-workflow.plan_set_active", detail="usage")`
- **立項、動態排程與自省**：`@{task}("agents-workflow.plan_new", detail="usage")`、`@{task}("agents-workflow.plan_add", detail="usage")`、`@{task}("agents-workflow.plan_insert", detail="usage")`、`@{task}("agents-workflow.workflow_list")`、`@{task}("agents-workflow.workflow_show", detail="usage")`
- **門禁過站、恢復與檢索**：`@{task}("agents-workflow.plan_check", detail="usage")`（重驗已過步階防篡改、貪婪推進並**自動腳手架下一前沿模板**）、`@{task}("agents-workflow.plan_resume", detail="usage")`、`@{task}("agents-workflow.plan_search", detail="usage")`
- **授權覆寫與歸檔（`[GATED]`）**：`@{task}("agents-workflow.plan_override", detail="usage")`、`@{task}("agents-workflow.plan_archive", detail="usage")`

> [!IMPORTANT]
> **JIT 讀 `Guide:` 鐵律**：動手編輯任何前沿步階產物前，**強制先精讀** `plan check` / `plan resume` 回報之 `Guide:` 參考手冊與對應技能，嚴禁憑記憶盲推。

- 需求釐清與決策對齊 (`aw.discuss`)：[discuss.md](./references/discuss.md)（雙模協同 @{skill}("discuss")）
- 單步快速迭代與微調實驗 (`aw.revision`)：[revision.md](./references/revision.md)
- 中斷現場凍結與閱後即焚交接 (`aw.handoff`)：[handoff.md](./references/handoff.md)（搭配 @{skill}("pause") / @{skill}("continue")）
- 五步實證深度調研 (`aw.research`)：[research.md](./references/research.md)
- 長任務批次自治規劃與總驗收 (`aw.batch`)：[batch_plan.md](./references/batch_plan.md)｜[batch_review.md](./references/batch_review.md)（搭配 @{skill}("workflow-batch") / @{skill}("auto")）
- 相關中樞工具：連續推進 @{skill}("auto")｜待辦 @{skill}("todo")｜路線圖 @{skill}("roadmap")｜排程 @{skill}("queue")｜盲眼審查 @{skill}("blind-subagent")

## 5. 模板唯讀真理與極簡狀態卡 End Turn

1. **模板真理**：產物一律由 CLI 自動腳手架或依 `template://` 範本（如 `@{path}("template://plan.tmpl.md")`）初始化；**嚴禁翻讀 `@{path}("workflow.archived://")` 歷史封存檔充當格式範本**；落檔必清零所有 `[待填寫]` 佔位符與模板 HTML 註解。
2. **極簡狀態卡與強制 End Turn**：完成節點產物並跑過 `@{task}("agents-workflow.plan_check")` 後，對話僅輸出 5~10 行極簡狀態卡（產出路徑、核心摘要、關鍵決策／待確認項、下一步詢問）並**立即 End Turn**（僅經顯式授權之 @{skill}("auto") 連續區間例外）。

## 常見踩坑指南 (Gotchas)

- **切勿手動竄改 `plan.md` 勾選狀態或偷改已過站檔案**：`plan check` 具防篡改重驗（`ANTI_TAMPER`），擅改 `[x]` 或事後破毀前置產物會直接退回前沿。
- **切勿未經當輪許可執行 `plan override` 或 `plan archive`**：兩者皆屬 `[GATED]` 不可逆或跳站操作，須先請示獲准並帶入真實理由 `-m` 與 `--approve=<token>`。
- **切勿忽略 `IDLE` 計畫而重複 `plan new`**：既有步驟跑完但未掛 `aw.close` 時計畫處於 `IDLE`（而非已結案），同主題應直接原地 `plan add` 延續，或確認完工後掛 `aw.close` 結案。
