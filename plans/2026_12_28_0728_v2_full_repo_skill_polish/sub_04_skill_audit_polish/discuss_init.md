# 目標對齊與決策討論 (Discussion & Decisions)

> **建立日期**：2026-12-28  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與問題定義 (Context & Problem Statement)

- **原始需求與核心目標**：從第一性原則出發，調研 2025–2026 最新 `AGENTS.md`、Agent Skills 與 Context Engineering 實證研究文獻與官方工程指南，對比本倉現行 `SkillDesignStandards.md`、`AgentsStandards.md` 與 `skill-audit` 準則，找出過時假設、盲區與可優化原則；經討論拍板後於本子計畫升級通用 Skill 設計準則 SSOT（`SkillDesignStandards.md` + `skill-audit` 全套參考），供後續 `sub_05` 基於新標準對全倉進行正式審計。
- **既有資產復用與查重 (Reuse Discovery)**：本倉已具備 `SkillDesignStandards.md`（由 `skill-audit` 與 `skill-creator` 共同引用之設計準則 SSOT）、`skill-audit/{SKILL.md,references/{audit-rubric,refactoring-patterns,ab-eval-guide}.md}`，以及 `AgentsStandards.md`。
- **明確排除邊界 (Explicitly Excluded)**：本子計畫（`sub_04`）不直接大規模修改全倉 36 支既有業務 Skill（全倉審計與重構留待 `sub_05` 依新版 `skill-audit` 執行）；不變更 `agents-workflow` Python 編譯器引擎除非調研結論明確要求並另獲確認。
- **影響範圍與依賴邊界**：`yscb/source/agents-workflow/assets/standards/SkillDesignStandards.md`、`yscb/source/agents-workflow/assets/skills/skill-audit/**`、選配同步 `skill-creator` 與 `AgentsStandards.md` 涉及之對齊條目。

---

## 2. 決策紀錄與確認清單 (Decision Records)

- **DR-01（調研先行、實證驅動）**：先執行 `aw.research@agents_skill_first_principles` 蒐集 2025–2026 最新 `AGENTS.md` / Agent Skills 實證論文與官方工程指南，逐條對照本倉現行準則產出 `R01_agents_skill_first_principles.md`，經逐項討論拍板後再動手修訂。
- **DR-02（統一通用 SSOT 零漂移）**：拍板之第一性原則將同步寫入共享上游 `SkillDesignStandards.md` 與 `skill-audit` 全套審計／重構／評估手冊，確保 `skill-audit` 與 `skill-creator` 共享同一套通用標準。
- **DR-03（分階段反審全倉）**：`sub_04` 完成準則升級與熱部署後，於 `sub_05` 以新版 `skill-audit` 作為正式依據對全倉 Skill 執行審計與優化。
- **開放議題與待確認項**：無（已確認起手，轉入 `aw.research@agents_skill_first_principles`）。

- [x] 確認核心目標、驗收準則與排除邊界皆已與開發者對齊
