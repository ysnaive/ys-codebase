---
name: plan
description: 編排、初始化與推進 Plan × Step × Workflow 計畫容器，維護 plans/ 目錄與 plan.md 單一前沿帳本。觸發情境：判定原地延續或新建計畫容器、調整步階序列、推進前沿門禁或操作 yscb aw plan 指令時。
---

# 計畫編排與執行引擎中樞 (`plan`)

統管計畫容器決策、`plan.md` 單一前沿推進與模板／狀態卡交付。

## 1. 核心模型與容器決策

- **模型**：`Plan`（`@{path}("aw.plans://")` 獨立目錄 + `plan.md`，狀態 `ACTIVE`/`PAUSED`/`IDLE`/`CLOSED`；大型任務可拆 `aw.sub-plan@<slug>`，帳本記為 `aw.sub-plan@<slug>#<NN>`，最多兩層，前沿到達時引擎自動 JIT 建立空 `IDLE` 子帳本但不切 `active_plan`，須以 `plan set-active <parent>/sub_<NN>_<slug>` 或 `-p` 切入再 `plan add`）× `Step`（單一前沿 `[/]`）× `Workflow`（展開步階鏈）× `Wire`（跨模組織入）。`--model` 填入當輪平台宣告模型，無宣告填 `Unknown`。

```markdown
plan 容器決策檢核表：
- [ ] 1. 執行 `@{task}("agents-workflow.plan_status")` 盤點未歸檔計畫與活躍焦點
- [ ] 2. 判定原地延續（含 IDLE、roadmap.md 或 aw.todo@TODO-XX 帳本）vs. 新建容器 vs. 先純對話收斂
- [ ] 3. 需求邊界未拍板前先純對話收斂或掛探索 Step（`aw.discuss@init`／調研流），不預掛交付流；邊界已明確則直接掛目標交付流（仍不預掛 `aw.close`）
- [ ] 4. 完成前沿產物並過 `plan check` 後，輸出 5~10 行狀態卡並 End Turn（僅顯式 @{skill}("auto") 連續區間例外）
```

- **原地延續 vs. 新建**：同主題未歸檔計畫以 `plan set-active` + `plan add/insert` 原地延續；全新主題才 `plan new`。需落檔討論一律寫入計畫目錄 `discuss_<topic>.md`，嚴禁寫入 IDE 私有暫存目錄。
- **多計畫／多 Session／多子代理隔離紀律**：`active_plan` 為工作區單一共享焦點。單計畫時可沿用無參預設；一旦工作區並存 `>= 2` 筆未結案計畫（含多開 Session 平行或跨不同 `sub_XX` 子計畫平行），新建非主計畫必附 `--no-active`（`plan new` / `todo promote` / `roadmap promote` 皆適用）、嚴禁擅跑 `plan set-active` 搶奪工作區焦點，且該對話內**每條 `plan` 指令一律顯式帶 `-p <plan_rel>`**（或 `[plan]` 參數）。同計畫內之子代理不得直接操作 `aw plan` 改寫帳本，統一由主代理收斂過站。

@{slot}("PLAN_PREFLIGHT_CHECKS")

## 2. 核心 CLI 與按需手冊導航

- **立項與排程**：`@{task}("agents-workflow.plan_status")`｜`@{task}("agents-workflow.plan_new", detail="usage")`｜`@{task}("agents-workflow.plan_add", detail="usage")`｜`@{task}("agents-workflow.plan_insert", detail="usage")`
- **推進與恢復**：`@{task}("agents-workflow.plan_check", detail="usage")`（防篡改全量重驗並推進前沿）｜`@{task}("agents-workflow.plan_resume", detail="usage")`
- **`--auto` 透傳旗標**：僅於開發者顯式授權 @{skill}("auto") 時附加於 `plan new/add/insert/check`，切換自動模式參考文獻並透傳予下游門禁；未獲授權嚴禁附加。
- **獲准結案單行串接**：若開發者已明示最終結案，完成最終交付步階後可直接單行串接 `plan check && plan add aw.close && plan check` 封口至 `CLOSED`；未明示結案則維持 `IDLE`。
- **工作流目錄與進階 CLI**：查已註冊工作流全表、`search`、`archive` 或 `[GATED]` 指令（`override`）請讀 [workflow-catalog.md](./references/workflow-catalog.md)（或跑 `@{task}("agents-workflow.workflow_list")`）。
- **JIT 讀 `Guide:` 與 `Skills:`**：編輯前沿產物前先精讀 CLI 回報之 `Guide:` 與 `Skills:` 實體路徑，一律依 CLI 腳手架或已發布範本初始化，嚴禁翻讀 `@{path}("aw.archived://")` 舊檔當格式範本（跨階段續作僅可按需查閱 `plan status` 提示之 `Recent closed` 結案摘要掌握前序業務脈絡）。
- **常用單層手冊**：[discuss.md](./references/discuss.md)｜[revision.md](./references/revision.md)｜[handoff.md](./references/handoff.md)｜[research.md](./references/research.md)｜[batch_plan.md](./references/batch_plan.md)｜[batch_review.md](./references/batch_review.md)。
@{slot}("PLAN_SELECTION_HINTS")

## 常見踩坑指南 (Gotchas)

- **禁手改 `plan.md` 勾選態或破壞已過站產物**：`plan check` 具 `ANTI_TAMPER` 重驗，擅改直接退回前沿（合法上游回寫須維持原門禁合規）。
- **禁未獲當輪許可執行 `plan override` 或擅跑 `plan archive`**（`plan override` 為 `[GATED]` 須附 `--approve=<token>` 與 `-m`；`plan archive` 為 `[CONDITIONAL]`，僅於開發者明示歸檔時執行）；**禁把 `IDLE` 當已結案重複 `plan new`**。
