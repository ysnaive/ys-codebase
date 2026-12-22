---
name: research
description: 針對高複雜度命題與多候選方案執行結構化五步深度調研與三出口裁決，產出 R{NN}_{topic}.md 報告。觸發情境：顯式呼叫或要求深度技術選型與架構評估時。
---

# 深度調研與二級工作流路由 (Research)

本技能統一調度調研類複合工作流，透過「命題定界 → 事實取證 → 剖析權衡 → 反方拷問 → 定論出口」五步認知骨架產出客觀證據導向之決策報告，嚴禁跳過取證階段預先拍板。

> [!NOTE]
> **邊界轉交**：方案已明確之常規交付直接遵循 @{skill}("workflow-sop")；執行中途遭遇異常或範疇衝突請改走 @{skill}("discuss")。

## 1. 僅顯式觸發與雙軌生命週期

1. **僅被動顯式觸發 (`Explicit / Requested Only`)**：獨立前置調研僅在開發者提出評估探討需求或顯式呼叫 @{skill}("research") 時啟動，嚴禁於一般計畫推進中途擅自開闢重型調研。
2. **雙軌生命週期（對話收斂 → 實體固化）**：
   - **輕量前置探索**：尚未要求立項留痕前，可先於對話收斂命題邊界與初步發現，不主動於磁碟建空檔。
   - **正式固化落檔**：開發者指示立項或需正式留存證據時，啟動下方調研工作流建立 `R{NN}_{topic}.md`（範本 `@{path}("template://RXX_research_report.tmpl.md")`），由 `changelog.md` 逐節守門。

## 2. 通用五步調研認知骨架

開始執行或推進任何調研步階前，**強制精讀**通用執行手冊：[research.md](./references/research.md)（涵蓋 `aw.research_frame` ~ `aw.research_conclude`、反陪跑原則、支柱一盲眼探索與三出口卡片格式）。

## 3. 二級調研工作流路由表

| 調研工作流 | 適用命題 | 啟動指令 |
| :--- | :--- | :--- |
| `aw.research` | 跨領域通用方案評估與風險比較 | `@{task}("agents-workflow.plan_new") <slug> -s aw.research@<topic> --model "<Model>"` |
@{slot}("RESEARCH_TYPES")

- 若於既有進行中計畫內追加調研，改用 `@{task}("agents-workflow.plan_add") <調研工作流>@<topic> --model "<Model>"` 或 `@{task}("agents-workflow.plan_insert")`；可用 `@{task}("agents-workflow.workflow_show", detail="usage")` 預覽實際展開之步階鏈。

## 4. 三出口流轉裁決與結案閉環

調研推進至 `aw.research_conclude` 時，必須先依 [research.md](./references/research.md) 呈遞極簡三出口裁決卡並 **End Turn 等待開發者拍板**：
1. **出口 ① 升級實施**：於同計畫以 `@{task}("agents-workflow.plan_add") <實作工作流>` 原地銜接，或轉交 @{skill}("new-plan") 立項。
2. **出口 ② 路線圖／待辦儲備**：遠期方案寫入 @{skill}("roadmap")，局部衍生動作登錄 @{skill}("todo")。
3. **出口 ③ 放棄歸檔**：方案不可行或成本過高，記錄原因後結案歸檔。

獲開發者明確拍板後，於 `R{NN}_{topic}.md` `§5` 勾選簽核項 `- [x]` 並執行 `@{task}("agents-workflow.plan_check", detail="usage")` 完成最終過站。

## 常見踩坑指南 (Gotchas)

- **切勿在對話視窗貼出數百行調研長文取代落檔**：正式調研成果以 `R{NN}_{topic}.md` 為唯一真理，對話僅呈遞精簡摘要與出口卡片。
- **切勿在開發者拍板前搶先勾選 `§5` 簽核項或開工實作**：`aw.research_conclude` 門禁刻意以未勾選核取方塊回報 `[WAITING_APPROVAL]` 攔截未確認流轉，必須先 End Turn 等待裁決。
- **切勿在 `aw.research_evidence` 偷跑下結論或於 `aw.research_analyze` 硬湊假陪跑方案**：取證必須保持中立客觀，若屬純機制剖析則深挖證據即可，無須虛構弱方案充數。
