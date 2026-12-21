@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)
# 軟體研發探索與子代理委派補充指引 (Exploration & Delegation)

本檔案於 `agents-workflow-coding:subagents` 非 `"off"` 時自動物化，停用（`"off"`）時編譯器自動空檔剔除不落盤。

- **跨模組盲眼探索**：遇複雜跨子系統缺陷時，依 `@{path}("standard://BlindSubagentStandards.md")` 派發唯讀子代理獨立歸因，避免主對話錨定偏見。
- **正交職責實作拆派**：僅對檔案邊界清晰、契約已定稿之平行子模組委派實作子代理；主代理負責最終整合與回歸驗收。
@{if.end}()
