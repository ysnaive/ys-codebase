# Phase 04：實作步驟與文檔衝擊定稿契約 (`code.P04`)

- **載體**：逐項推進寫 `P04_implementation_plan.md`（同步左移對帳 `P01 <-> P06` 需求覆蓋）；連續推進寫 `P{XX}-{YY}_auto.md` `§4`。
- **動刀前合規守門 (`Pre-Code Constitutional Analyze Gate`)**：核對 `DR-XX` 零漏接、排除邊界零偷渡、既有組件零重造輪子，並對照 `@{path}("standard://CodeQualityStandards.md")` 與雙層文檔（`docs/` + Docstrings）衝擊盤點。
@{if.begin}(config="agents-workflow-coding:subagents", value="auto")
- **盲審委派**：跨模組或新建模組設計須依 `@{path}("standard://BlindSubagentStandards.md")` 派發唯讀盲審子代理執行 Pre-Code 靜態審查。
@{if.elif}(config="agents-workflow-coding:subagents", value="manual")
- **內聯自檢**：由主代理完成結構化內聯自檢；高風險設計可由開發者按需呼叫 @{skill}("blind-subagent")。
@{if.else}()
- **純內聯自檢**：於當前視窗完成結構化合規自檢後即可動刀實作。
@{if.end}()

@{slot}("CODE_P04_GUIDES")
