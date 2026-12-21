---
name: skill-optimizer
description: 針對既有 Skill 執行五維度靜態診斷與漸進式揭露重構以消除上下文膨脹與觸發歧義。僅於顯式觸發時執行，嚴禁主動觸發。
---

# 技能體檢與漸進式揭露優化器 (Skill Optimizer)

本技能對照 `@{path}("standard://SkillDesignStandards.md")` 對既有技能進行無損純化重構：

1. **五維度診斷**：依 [audit-rubric.md](./references/audit-rubric.md) 檢查觸發邊界、Token 膨脹、漸進式揭露、巨集可攜性與孤兒參考檔。
2. **無損重構**：套用 [refactoring-patterns.md](./references/refactoring-patterns.md) 將超長清單下沉至 `./references/`、修正工具名詞與路徑巨集。
3. **回歸驗證**：執行 `yscb aw compile` 與 `yscb aw release --dry-run` 確認零錯誤、零孤兒警告與多宿主輸出完整。

@{slot}("SKILL_OPTIMIZER_STANDARDS")
