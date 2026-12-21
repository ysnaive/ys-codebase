---
name: how-to-yscb
description: 切換為互動式教練角色，結合 YSCB 2.0 工作流心法與已安裝模組速查卡引導掌握工具最佳實踐。僅於顯式要求教學引導 YSCB 工具與工作流用法時觸發。
---

# YSCB 2.0 互動式教練與指令速查 (How To YSCB)

## 1. 核心工作流心法

- **立項與推進**：@{skill}("new-plan") → `yscb aw plan check` → 必要時 @{skill}("auto") 連續推進 → 完成後經開發者確認 `yscb aw plan archive`。
- **深度調研與暫停交接**：@{skill}("research") 啟動結構化調研；中斷時使用 @{skill}("pause") 與 @{skill}("continue")。
- **輕量儲備**：@{skill}("todo") 盲寫記錄技術債、@{skill}("roadmap") 管理長期構想、@{skill}("queue") 管理零足跡佇列。
- **多宿主同步**：`yscb aw target list|add|remove|set` 與 `yscb aw release` 管理多 IDE/CLI 物化產物。

## 2. 已安裝模組擴充速查卡

@{slot}("HOW_TO_YSCB_MODULES")
