---
name: workflow-research
description: 執行結構化技術／架構調研與多方案權衡分析，產出落檔於 plans/ 之正式調研報告（R{NN}_{topic}.md）。觸發情境：要求進行技術調研、架構剖析、方案選型評估、或落檔正式調研報告時。
---

# 深度調研工作流薄卡 (`aw.research` 家族)

本薄卡為結構化技術與架構調研之快速導航入口；計畫容器決策（原地延續 vs. 新建）與 `plan.md` 單一前沿帳本規則一律遵循 @{skill}("plan")。

## 適用時機與領域特化優先表

凡有匹配之**領域特化調研工作流**時，**一律優先選用特化工作流**；僅於無匹配領域特化流時採用基座 `aw.research`：

| 工作流 ID | 適用領域與涵蓋步階 | 起手指令 |
| :--- | :--- | :--- |
| `aw.research`（基座通用） | 跨領域 5 步調研骨架（`frame` → `evidence` → `analyze` → `challenge` → `conclude`） | `@{task}("agents-workflow.plan_new") <slug> -s aw.research@<topic> --model "<Model>"` |
@{slot}("WORKFLOW_RESEARCH_SPECIALIZATIONS")

## 核心紅線與前置條件

1. **純唯讀零修改紅線**：調研期間**嚴禁修改生產源碼、測試或正式文檔**（臨時驗證原型僅限計畫目錄 `poc/`）；若確須對工作區執行受控改碼實驗，必先獲開發者許可並顯式 `@{task}("agents-workflow.plan_insert") aw.revision@<exp>`。
2. **嚴禁寫入 IDE 私有暫存目錄**：正式調研報告一律落檔於 `@{path}("workflow.plans://")` 計畫目錄之 `R{NN}_{topic}.md`，**嚴禁**寫入 `brain/` 等 IDE 私有暫存／Artifact 目錄。
3. **三出口裁決停靠**：完成 `§5` 前保留 `- [ ]`，執行 `@{task}("agents-workflow.plan_check")` 停靠 `[WAITING_APPROVAL]` 後呈遞三出口裁決卡等待開發者拍板。

## 啟動與推進方式

1. 先遵循 @{skill}("plan") 盤點活躍計畫：新建容器執行 `@{task}("agents-workflow.plan_new") <slug> -s <wf_id>@<topic> --model "<Model>"`；既有計畫原地延續執行 `@{task}("agents-workflow.plan_add") <wf_id>@<topic> --model "<Model>"`。
@{if.begin}(module="knowledge-db", has_skill="manual-kdb")
2. **語意檢索起手（先定位文檔與資產，嚴禁盲掃）**：展開探索與 §2 取證前，優先遵循 @{skill}("manual-kdb") 執行 `@{task}("knowledge-db.search") "<命題關鍵詞>" --ftype=md`（必要時補以 `-s` 檢索相關資產及 `@{task}("knowledge-db.means") "<術語>"` 對齊專有名詞），精準鎖定權威文檔與座標後再精讀，嚴禁未檢索直接跨目錄掃描。
@{if.else}()
2. **先檢索定位再精讀**：展開探索與 §2 取證前，先透過專案既有關鍵字／語意檢索工具鎖定權威文檔與目標座標再精讀，避免無目標全倉盲掃。
@{if.end}()
3. 進入前沿步階前精讀 `Guide:`（`@{path}("skill://plan/references/research.md")` 及領域差量手冊），逐節落檔 `R{NN}_{topic}.md` 並以 `@{task}("agents-workflow.plan_check")` 過站。

## 常見踩坑指南 (Gotchas)

- **切勿在軟體專案中退回基座 `aw.research`**：若上方特化表已註冊軟體實證調研流，應直接選用之以啟用 API 核實與呼叫端衝擊預檢。
- **切勿將正式調研報告寫入對話長文或 `brain/` 目錄**：所有調研產物以 `plans/<plan>/R{NN}_{topic}.md` 為唯一真理載體。
