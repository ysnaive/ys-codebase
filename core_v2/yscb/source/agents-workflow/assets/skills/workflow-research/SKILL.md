---
name: workflow-research
description: 執行跨領域五步認知調研與實證分析，產出 3 節自由正文之正式調研報告（R{NN}_{topic}.md）。觸發情境：要求進行技術／設計／方案調研、架構或機制剖析、可行性評估、或落檔正式調研報告時。
---

# 通用認知調研工作流薄卡 (`aw.research`)

本薄卡為跨領域調研（設計、架構、機制、方案選型或多面向盤點皆適用）之快速入口；計畫容器決策與 `plan.md` 帳本規則一律遵循 @{skill}("plan")。

## 五步認知斷點（3 節自由正文）

`aw.research@<topic>` 共用單一 3 節自由正文載體 `R{NN}_{topic}.md`（`§1 背景與調研目標` / `§2 核心分析與實證評估` / `§3 結論與後續建議`），透過五步認知聚焦斷點維持研究品質：

1. **`aw.research-frame`（問題界定）**：鎖定命題、邊界與考量維度（多面向調研附分片清單），寫妥 `§1` 過站。
2. **`aw.research-scout`（廣域探索）** *(首次進入停靠)*：橫向盤點當前公認成熟方案、既有先例／資產與相關領域全貌，不急於收窄視角。
3. **`aw.research-dive`（深度求索）** *(首次進入停靠)*：從 `scout` 觸及項目中篩選對本次命題真正有用的部分深入實證剖析，以**完全自由格式**撰寫 `§2`（嚴禁硬湊無意義陪跑方案）。
4. **`aw.research-verify`（反向反詰）** *(首次進入停靠)*：從目前結論反向回推是否真正適用本次命題的真實條件與約束、排除假陽性與漏洞；若有重大分歧須共同拍板，動態執行 `@{task}("agents-workflow.plan_insert") aw.discuss@<topic>`。
5. **`aw.research-conclude`（調研收斂）**：填妥 `§3`（保留 `- [ ]`），執行 `@{task}("agents-workflow.plan_check")` 停靠 `[WAITING_APPROVAL]` 後呈遞精簡結論卡詢問開發者後續動作。

## 核心紅線與啟動方式

1. **純唯讀零修改紅線**：調研期間**嚴禁修改正式生產資產或持久化組態**（一次性驗證原型僅限計畫目錄 `poc/`）；確須於工作區做受控實驗須先獲許可並 `plan insert aw.revision@<exp>`。
2. **嚴禁寫入 IDE 私有暫存目錄**：正式調研報告一律落檔於 `@{path}("workflow.plans://")` 下之 `R{NN}_{topic}.md`，**嚴禁**寫入 `brain/` 等私有暫存／Artifact 目錄。
3. **啟動與查閱手冊**：依 @{skill}("plan") 判定容器後執行 `@{task}("agents-workflow.plan_new") <slug> -s aw.research@<topic> --model "<Model>"`（或原地 `plan add aw.research@<topic>`），並精讀 `@{path}("skill://plan/references/research.md")`（含已安裝領域模組之取證與反詰指引）。

## 常見踩坑指南 (Gotchas)

- **切勿一次填完所有章節企圖跳過廣域探索與反向反詰**：`scout`、`dive`、`verify` 於首次進入時會停靠聚焦，應切實完成該階段認知動作後再 `plan check`。
- **切勿為填表硬湊陪跑方案，或將報告寫入對話長文／`brain/`**：`§2` 採自由格式，報告正文落檔於 `plans/<plan>/R{NN}_{topic}.md`。
