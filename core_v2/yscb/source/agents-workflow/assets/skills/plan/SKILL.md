---
name: plan
description: 編排、初始化與推進 Plan × Step × Workflow 計畫容器，維護 plans/ 目錄與 plan.md 單一前沿帳本。觸發情境：判定原地延續或新建計畫容器、調整步階序列、推進前沿門禁或操作 yscb aw plan 指令時。
---

# 計畫編排與執行引擎中樞 (Plan)

本技能統管計畫容器決策、`plan.md` 單一前沿推進與模板／狀態卡交付。

## 1. 核心模型與容器決策

- **模型**：`Plan`（`@{path}("workflow.plans://")` 獨立目錄 + `plan.md` 帳本，狀態為 `ACTIVE` / `PAUSED` / `IDLE` / `CLOSED`；大型任務可拆 `aw.sub-plan@<slug>#<NN>` 最多兩層）× `Step`（單一前沿 `[/]`）× `Workflow`（展開步階鏈）× `Wire`（跨模組自動織入）。`--model` 一律填當輪平台宣告模型，無宣告填 `Unknown`。

```markdown
plan 容器決策檢核表：
- [ ] 1. 執行 `@{task}("agents-workflow.plan_status")` 盤點未歸檔計畫與活躍焦點
- [ ] 2. 判定「原地延續（含 IDLE 或 promote 容器）vs. 新建容器 vs. 先對話收斂」，避免重複立項
- [ ] 3. 需求邊界未拍板前先掛起手探索 Step（`aw.discuss@init` 或調研流），不預掛交付流；若需求與驗收清單已明確，直接掛載目標交付流（無須多前置 `aw.discuss@init`），但仍不預掛 `aw.close`
- [ ] 4. 完成前沿產物並過 `plan check` 後，輸出 5~10 行狀態卡並 End Turn
```

- **原地延續 vs. 新建**：同主題未歸檔計畫（含 `IDLE`、`roadmap.md` 或帳本步階 `aw.todo#TODO-XX`〔CLI 傳入 `aw.todo@TODO-XX`〕）用 `plan set-active` + `plan add/insert` 原地延續；全新主題才 `plan new`。需落檔之討論一律寫入計畫目錄 `discuss_<topic>.md`（如 `discuss_init.md`），不寫入 IDE 私有暫存目錄（確保計畫目錄為唯一真理）。
- **寬泛需求先收斂**：需求過於抽象時先對話反問，不急建空容器。

@{slot}("PLAN_PREFLIGHT_CHECKS")

## 2. 日常核心 CLI 與按需手冊導航

- **立項與排程**：`@{task}("agents-workflow.plan_status")`、`@{task}("agents-workflow.plan_new", detail="usage")`、`@{task}("agents-workflow.plan_add", detail="usage")`、`@{task}("agents-workflow.plan_insert", detail="usage")`
- **推進與恢復**：`@{task}("agents-workflow.plan_check", detail="usage")`（重驗防篡改、推進前沿並自動腳手架下一模板）、`@{task}("agents-workflow.plan_resume", detail="usage")`
- **`--auto` 透傳旗標**：僅於開發者顯式授權 `@{skill}("auto")` 連續巡航時，於 `plan new`／`plan add`／`plan insert`／`plan check` 附加 `--auto`（將自動模式上下文透傳予步階參考文獻與下游門禁；未獲顯式授權嚴禁附加）。
- **工作流目錄與進階 CLI**：需查詢已註冊工作流／獨立步階全表、`search` 或 `[GATED]` 指令（`override`/`archive`）用法時，讀取 [workflow-catalog.md](./references/workflow-catalog.md)（或跑 `@{task}("agents-workflow.workflow_list")`）。
- **JIT 讀 `Guide:` 與 `Skills:`**：編輯任何前沿產物前，先精讀 `plan new`／`plan add`／`plan check` 回報之 `Guide:` 與 `Skills:` 實體路徑（門禁會依對應手冊校驗必要章節與檢查項），並一律依 CLI 腳手架或已發布範本（如 `@{path}("template://discuss.tmpl.md")`）初始化，不翻讀 `@{path}("workflow.archived://")` 舊檔當範本。
- **常用單層手冊**：[discuss.md](./references/discuss.md)｜[revision.md](./references/revision.md)｜[handoff.md](./references/handoff.md)｜[research.md](./references/research.md)｜[batch_plan.md](./references/batch_plan.md)｜[batch_review.md](./references/batch_review.md)。
@{slot}("PLAN_SELECTION_HINTS")
- **結案與 End Turn**：單步完成並過 `plan check` 後僅輸出極簡狀態卡（產出路徑、摘要、待確認項）並立即 End Turn（僅顯式授權之 @{skill}("auto") 連續區間例外）。

## 常見踩坑指南 (Gotchas)

- **切勿手改 `plan.md` 勾選狀態或破壞已過站產物合規性**：`plan check` 具 `ANTI_TAMPER` 全量重驗，擅改會直接退回前沿（合法回寫如 `code.p05` `BACKPROP` 更新 `P02`/`P03` 時，須維持原階段門禁合規）。
- **切勿未經當輪許可執行 `plan override` 或 `plan archive`**：兩者為 `[GATED]` 不可逆操作，須獲准並附理由 `-m` 與 `--approve=<token>`。
- **切勿把 `IDLE` 計畫當已結案而重複 `plan new`**：既有步驟跑完但未掛 `aw.close` 時屬 `IDLE`，應原地 `plan add` 延續或補掛 `aw.close` 結案。
