---
name: context-init
description: 載入專案核心規範、近期變更與進行中計畫狀態以完成對話熱啟動。僅於顯式要求初始化專案上下文時觸發。
---

# 對話上下文熱啟動 (Context Init)

1. 透過 `@{locale}("agent_tool.run_command")` 執行 `yscb status` 與 `yscb aw plan status`，掌握目前安裝模組與進行中計畫焦點。
2. 檢視當前活躍計畫之 `changelog.md` 與前沿步階參考檔；若為暫停中之交接計畫，依 @{skill}("continue") 恢復。
3. 專案專屬初始化補充：
@{slot}("WORKFLOW_CONTEXTINIT")
