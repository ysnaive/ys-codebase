---
name: skill-creator
description: 引導於專案組態層或生態系模組建立特化 Skill、插槽注入或工作流節點並完成編譯驗證。僅於顯式要求建立新 Skill 與擴充工作流規範時觸發。
---

# 技能與工作流擴充建置指南 (Skill Creator)

本技能遵循 `@{path}("standard://SkillDesignStandards.md")` 與 `@{path}("standard://YscbSkillDesignToolStandards.md")` 引導建立專案或模組級擴充：

1. **界定觸發軌跡**：確認新技能屬軌跡 A（被動攔截）或軌跡 B-Strict（顯式手動觸發），保持 `SKILL.md` 精簡並將長手冊拆至 `./references/*.md`。
2. **撰寫宣告與巨集**：於 `config://agents-workflow/contribute.json` 或模組 `contributes/agents-workflow.json` 宣告 `skills`、`inserts`、`actions` 或 `composites`；詳細擴充契約請見 [extension-guide.md](./references/extension-guide.md)。
3. **靜態驗證與發布**：執行 `yscb aw compile`（模組開發加跑 `yscb dev check <mod> --strict`）確認 0 錯誤與 0 孤兒參考檔後執行 `yscb aw release`。

@{slot}("SKILL_CREATOR_STANDARDS")
