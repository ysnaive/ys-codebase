---
name: workflow-research
description: 執行跨領域三步結構化調研與實證分析，產出 3 節自由正文之正式調研報告（R{NN}_{topic}.md）。觸發情境：要求進行技術／設計／方案調研、架構或機制剖析、可行性評估、或落檔正式調研報告時。
---

# 通用三步調研工作流薄卡 (`aw.research`)

本薄卡為跨領域調研（設計、架構、機制、方案選型或多面向盤點皆適用）之快速入口；計畫容器決策與 `plan.md` 帳本規則一律遵循 @{skill}("plan")。

## 三步實質章節對應（3 節自由正文）

`aw.research@<topic>` 共用單一 3 節自由正文載體 `R{NN}_{topic}.md`，三步 1:1 對應三個實質章節：

1. **`aw.research-frame`（`§1` 問題界定）**：鎖定命題、邊界與考量維度（多面向調研附分片清單）；若需求模糊先與開發者對齊，已確立則寫妥 `§1`。
2. **`aw.research-analyze`（`§2` 探索、實證剖析與反詰）**：依「廣域盤點成熟方案與既有先例 → 篩選高價值對象深度實證剖析（自由排版、禁湊陪跑方案）→ 由結論反推適用性與假陽性核實」三層心法寫妥 `§2`；若有重大分歧須共同拍板，動態執行 `@{task}("agents-workflow.plan_insert") aw.discuss@<topic>`。
3. **`aw.research-conclude`（`§3` 結論收斂）**：填妥 `§3`（保留 `- [ ]`），執行 `@{task}("agents-workflow.plan_check")` 停靠 `[WAITING_APPROVAL]` 後呈遞精簡結論卡詢問開發者後續動作。

## 核心紅線與啟動方式

1. **純唯讀零修改紅線**：調研期間**嚴禁修改正式生產資產或持久化組態**（一次性驗證原型僅限計畫目錄 `poc/`）；確須於工作區做受控實驗須先獲許可並 `plan insert aw.revision@<exp>`。
2. **嚴禁寫入宿主私有暫存目錄**：正式調研報告一律落檔於 `@{path}("workflow.plans://")` 下之 `R{NN}_{topic}.md`，**嚴禁**寫入宿主私有暫存／Artifact 目錄。
3. **啟動與查閱手冊**：依 @{skill}("plan") 判定容器後執行 `@{task}("agents-workflow.plan_new") <slug> -s aw.research@<topic> --model "<Model>"`（或原地 `plan add aw.research@<topic>`），並精讀 `@{path}("skill://plan/references/research.md")`（含已安裝領域模組之取證與反詰指引）。

## 常見踩坑指南 (Gotchas)

- **切勿省略廣域盤點與反向反詰就草率定論**：`§2` 動筆前先橫向盤點既有資產與成熟方案，定論前反向查驗假陽性與約束邊界。
- **切勿為填表硬湊陪跑方案，或將報告寫入對話長文／宿主私有暫存目錄**：`§2` 採自由格式，報告正文落檔於 `@{path}("workflow.plans://")/<plan>/R{NN}_{topic}.md`。
