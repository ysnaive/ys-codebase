---
name: new-plan
description: 針對新任務執行立項前檢、JIT 延遲建檔與工作流選型分流。觸發情境：顯式呼叫或提出新功能、重構、修訂、調研與母傘主計畫立項需求時。
---

# 新計畫立項與工作流分流 (New Plan)

本技能負責新任務開立前的邊界訪談、工作流選型與計畫目錄初始化；建立後之步階推進一律交由 @{skill}("workflow-sop") 接管。

> [!NOTE]
> **邊界轉交**：接續進行中計畫請用 @{skill}("continue")；盤點或啟動長期儲備提案請用 @{skill}("roadmap")；速記微觀待辦請用 @{skill}("todo")；深度多方案選型調研請用 @{skill}("research")。

## 1. 核心原則：JIT 延遲建檔與原地復用

- **JIT 延遲建檔（先討論落檔、後展規格）**：
  - 當開發者已提出具體評估／討論議題（含前置調研、邊界衝突檢查或要求產出立項討論文件）時，應直接以 `@{task}("agents-workflow.plan_new") <slug> -s aw.discuss --model "<Model>"` 於 `@{path}("workflow.plans://")` 建立計畫並將討論稿落於 `discuss_init.md`（**嚴禁**將計畫討論稿寫入 IDE 私有目錄如 `.gemini/brain/` 或繞過 `plans/`）。
  - 僅當需求極度抽象寬泛（例如只說「幫我優化一下」）時，才先於對話反問收斂再建計畫；且在 `aw.discuss` 決議拍板前，**嚴禁提前預產後續規格／實作步階檔**（如 `P01~P07`、`R01`）。
- **晉升計畫原地復用鐵律 (`In-Place Promoted Plan Reuse`)**：若目標計畫已由 `@{task}("agents-workflow.roadmap_promote")` 或 `@{task}("agents-workflow.todo_promote")` 建立（目錄內已含 `roadmap.md` 或 `changelog.md` 已掛載 `aw.todo@TODO-XX`），**嚴禁另開第二個時間戳新目錄**！必須直接鎖定該既有計畫（`@{task}("agents-workflow.plan_set_active", detail="usage")`），並以 `@{task}("agents-workflow.plan_add")` / `insert` 原地補足後續工作流步階。

## 2. 立項前檢核表 (Pre-Flight Checklist)

```markdown
new-plan 立項前檢核表：
- [ ] 步驟 1：執行 `@{task}("agents-workflow.plan_status")` 盤點現有活躍計畫與命名，確認無重複立項或可原地復用之晉升計畫
- [ ] 步驟 2：完成五軸反詰掃描（既有資產復用、預設副作用、生命週期回退、跨切面不變量、顯式排除邊界）
- [ ] 步驟 3：依下方路由規則（及 `@{task}("agents-workflow.workflow_list")`）選定合適工作流或母傘拆解結構
- [ ] 步驟 4：執行 `@{task}("agents-workflow.plan_new", detail="usage")` 建立並鎖定焦點（務必帶入 `--model`），輸出極簡立項狀態卡並立即 End Turn 等待確認
```

- 確認是否需採母傘主從架構（最多兩層）：頂層計畫附 `umbrella_overview.md`（範本 `@{path}("template://umbrella_overview.tmpl.md")`），子計畫以 `@{task}("agents-workflow.plan_new") <sub_slug> --parent <plan>` 開立並同步登記於父計畫藍圖。
@{slot}("NEW_PLAN_PREFLIGHT_CHECKS")

## 3. 工作流選型與路由規則

- 探索性高複雜度命題或方案權衡：轉交 @{skill}("research")（`aw.research@<topic>` 或領域調研流）。
- 需求明確、單步可控之小幅修訂：`@{task}("agents-workflow.plan_new") <slug> -s aw.revision --model "<Model>"`。
- 需求尚待對齊或跨多步階正式交付：以 `@{task}("agents-workflow.plan_new") <slug> -s aw.discuss --model "<Model>"` 起手，或附加選定之領域複合工作流（可先以 `@{task}("agents-workflow.workflow_show", detail="usage")` 預覽展開步階）。
@{slot}("NEW_PLAN_ROUTING_RULES")

## 4. 立項完成與交棒

建立計畫並鎖定活躍焦點後，呈遞極簡立項狀態卡（含計畫路徑、選定步階與首個前沿動作）並 **End Turn 等待確認**；獲確認後依 @{skill}("workflow-sop") 推進首個前沿步階。

## 常見踩坑指南 (Gotchas)

- **切勿將立項討論文件寫入 IDE 私有暫存目錄**：只要有具體討論議題需落檔，一律透過 `@{task}("agents-workflow.plan_new") <slug> -s aw.discuss` 落於 `@{path}("workflow.plans://")/<plan>/discuss_init.md`；JIT 延遲是指討論定案前不得預建 `P01~P07` 或 `R01`。
- **切勿在 `roadmap promote` / `todo promote` 後重複開立新計畫**：晉升指令已建立合法計畫目錄與 `changelog.md`，一律原地擴充步階即可。
- **切勿忽略 `@{task}("agents-workflow.workflow_list")` 自省**：不確定專案已註冊哪些領域複合流時，先查詢再立項，嚴禁臆測節點名稱。
