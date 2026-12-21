---
name: new-plan
description: 針對新任務執行立項前檢、工作流選型與計畫建立。觸發情境：顯式呼叫或提出新功能、重構、修訂、調研立項需求時。
---

# 新計畫立項與工作流分流 (New Plan)

## 1. 立項前檢 (Pre-Flight Checks)

- 透過 `yscb aw plan status` 確認目前活躍計畫與命名，避免與既有進行中計畫重疊。
- 釐清任務目標、明確排除邊界與是否需拆分為母傘主計畫與 `sub_XX` 子計畫（最多兩層）。
@{slot}("NEW_PLAN_PREFLIGHT_CHECKS")

## 2. 工作流選型與路由規則

- 探索性高複雜度命題：轉交 @{skill}("research")。
- 單步明確小修訂：`yscb aw plan new <slug> -s aw.revision`。
- 需先訪談對齊需求：`yscb aw plan new <slug> -s aw.discuss`。
@{slot}("NEW_PLAN_ROUTING_RULES")

## 3. 執行與確認

建立計畫並鎖定活躍焦點後，立即依 `@{skill}("workflow-sop")` 推進首個前沿步階。
