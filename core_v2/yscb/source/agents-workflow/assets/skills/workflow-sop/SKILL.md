---
name: workflow-sop
description: 管理第零公理計畫生命週期、帳本推進與標準交付流程。觸發情境：推進計畫步階、編輯計畫目錄產物、執行 yscb aw plan 指令或查閱階段工程契約前。
---

# 通用工作流與計畫執行準則 (Workflow SOP)

本技能為跨領域通用的唯一被動工作流 SOP，負責驅動 `changelog.md` 單一前沿狀態機與標準產物交付。

## 1. 第零公理與狀態機操作

- **唯一真理帳本**：每項計畫目錄皆以 `changelog.md` 記錄步階（`[ ]` 待執行、`[/]` 當前前沿、`[x]` 驗過、`[-]` 授權跳過）與倒序審計紀錄。
- **焦點鎖定**：操作前以 `yscb aw plan current` 確認鎖定焦點，必要時以 `yscb aw plan set-active <plan>` 切換。
- **過站守門**：完成當前前沿產物後一律執行 `yscb aw plan check` 推進狀態；遇阻塞或範圍異動時改觸發 @{skill}("discuss")。

## 2. 通用節點參考手冊

- 需求釐清與決策對齊 (`aw.discuss`)：[discuss.md](./references/discuss.md)
- 單步快速迭代 (`aw.revision`)：[revision.md](./references/revision.md)
- 中斷現場凍結與交接 (`aw.handoff`)：[handoff.md](./references/handoff.md)

## 3. 工作流選型與領域擴充導航

| 工作流節點 | 適用情境 |
| :--- | :--- |
| `aw.discuss` | 需求對齊、異常歸因或設計決策討論 |
| `aw.revision` | 邊界明確之單步快速迭代修訂 |
| `aw.research` | 跨領域五步深度調研（由 @{skill}("research") 二級調度） |
@{slot}("WORKFLOW_PLAN_TYPES")
