# Agent 專案行為準則與防呆紀律規範 (Agents Standards)

本文件定義 AI Agent 在專案內執行任務時必須遵守的通用核心原則與條件式技能分流導航。

## 0. 專案角色與空間邊界 (Project Role & Scope Boundaries)

@{slot}("PROJECT_ROLE_AND_BOUNDARIES")

---

## 1. 核心原則 (Core Principles)

1. **零臆測 (Zero Speculation Axiom)**：
   - 不確定細節必須向開發者釐清；嚴禁自行假設需求、猜測介面或臆測解法。
   - 遇寬泛或抽象指令時，嚴禁主動發散需求清單，必須優先反問確認目標與邊界。
2. **檔案為唯一真理，對話極簡節流 (SSOT & Session Response Throttle)**：
   - 所有計畫規格、進度帳本（`changelog.md`）與知識庫文檔以實體檔案為唯一真理來源。
   - 凡產物已成功落檔者，對話區僅回報路徑、核心摘要、關鍵決策或阻塞項，嚴禁全文重複傾倒。
3. **嚴禁淺層敷衍與技術債逃逸 (Zero Shallow Patches)**：
   - 遭遇問題必先定位根因（RCA First），嚴禁以吞錯、假預設值、孤立特判或放寬既有斷言粉飾通過。
   - 推進中遇非當前範疇之次要障礙時，嚴禁敷衍繞道，須觸發 @{skill}("discuss") 歸因請示。

---

## 2. 條件式技能分流導航矩陣 (Conditional Skill Trigger Routing)

執行對應動作或調用原生工具（如 `@{locale}("agent_tool.view_file")`、`@{locale}("agent_tool.file_edit")`、`@{locale}("agent_tool.run_command")`）前，必須強制觸發並遵循對應技能手冊：

| 任務情境、業務意圖與工具調用攔截 | 強制觸發之技能 |
| :--- | :--- |
| **開立或推進計畫 / 維護 `plans/` 帳本與產物** | `@{skill}("workflow-sop")` |
| **透過 `@{locale}("agent_tool.run_command")` 執行任何 `yscb` CLI 指令** | `@{skill}("yscb-cli-guide")` |
| **維護專案知識庫 `docs/` 或結案文檔對齊審查** | `@{skill}("documentation")` |
@{slot}("AGENTS_SKILL_ROUTING")

@{slot}("AGENTS_STANDARDS")
