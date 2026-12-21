---
name: research
description: 針對高複雜度命題與多候選方案執行結構化五步深度調研與三出口裁決。觸發情境：顯式呼叫或要求深度技術選型與架構評估時。
---

# 深度調研與二級工作流路由 (Research)

本技能統一調度調研類複合工作流，嚴禁跳過取證階段預先拍板。

## 1. 通用五步調研認知骨架

詳閱通用調研執行手冊：[research.md](./references/research.md)（產出 `R{NN}_{topic}.md`，範本位於 `@{path}("template://RXX_research_report.tmpl.md")`）。

## 2. 二級調研工作流路由表

| 調研工作流 | 適用命題 | 啟動指令 |
| :--- | :--- | :--- |
| `aw.research` | 跨領域通用方案評估與風險比較 | `yscb aw plan new <slug> -s aw.research@<topic>` |
@{slot}("RESEARCH_TYPES")

## 3. 三出口流轉裁決

調研收斂於 `aw.r05_conclude` 時，必須向開發者呈遞三出口選項：① 原地升級實施、② 轉入 Roadmap 長期儲備、③ 結案歸檔。
