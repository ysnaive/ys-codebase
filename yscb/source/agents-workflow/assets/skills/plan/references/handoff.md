# 中斷現場凍結交接契約 (`aw.handoff`)

本手冊定義通用 `aw.handoff` 步階之現場凍結、五段式高密度交接契約與閱後即焚（Burn-After-Reading）恢復機制，搭配 @{skill}("pause") 與 @{skill}("continue") 運作。

## 1. 載體與凍結機制

- **載體**：計畫目錄下之 `handoff.md`（範本 `@{path}("aw.template://handoff.tmpl.md")`），由 `@{task}("agents-workflow.plan_insert") aw.handoff` 於當前活躍前沿之前插隊並自動配發 `#01`/`#02` 序號（帳本記為 `aw.handoff#01`）。
- **停駐 `PAUSED` 狀態**：寫妥 `handoff.md` 後執行 `@{task}("agents-workflow.plan_check")`，引擎以 AST 驗證檔案非空、無殘留佔位符與模板註解；驗證通過後因 `aw.handoff` 綁定 `on_resume` 鉤子，計畫會安全停駐於 `PAUSED` 狀態（不會提前標記 `[x]`），等待新對話消費。

## 2. `handoff.md` 五段式高密度交接契約

為確保接手 Agent 於 10 秒內零斷層續作、避免重探檔案或翻找歷史對話日誌，`handoff.md` 必須客觀涵蓋以下五項要素：

1. **當前進度與已完成事實**：已落地完成之產物、子任務與通過驗證之範圍。
2. **未完事項與中斷斷點**：精確標記做到哪個步階／檔案／子項、尚待收尾的邏輯或暫存狀態。
3. **踩坑與關鍵注意事項**：本輪已踩過之陷阱、環境限制、不可誤觸之紅線或已排除之無效假設。
4. **高密度上下文交接 (`Compressed Task Context`)**：將本輪對話已與開發者確認、但**尚未寫入正式規格檔**的具體拆解清單、歸戶映射、口頭共識與已查明之檔案行號座標高密度壓縮內嵌於此；**嚴禁僅寫「已完成 N 項分析」等空泛摘要**。
5. **下一次接手第 1 步 (`Immediate Next Actions`)**：明確寫出新對話消費本檔後第一個要讀取的檔案或執行的具體指令，嚴禁寫「繼續開發」等模糊字眼。

## 3. 閱後即焚與無快照恢復膠囊 (`@{task}("agents-workflow.plan_resume")`)

- **有 `handoff.md`（暫停消費路徑）**：新對話呼叫 `@{task}("agents-workflow.plan_resume") [-p <plan>]` 時，系統先重驗 `handoff.md` 門禁，隨後於終端輸出完整交接全文、**物理刪除 `handoff.md`**、將 `aw.handoff` 標記為 `[x]`（並清空檔案綁定，使後續 `plan check` 防篡改重驗永久免疫），前沿自動恢復至原中斷步階。
- **無 `handoff.md`（確定性恢復膠囊路徑）**：若當前前沿並非暫停中之 `aw.handoff`，`@{task}("agents-workflow.plan_resume")` 會直接由 `plan.md`、現有討論／規格檔之 `DR-XX` 決策、未勾選核取方塊與最近審計事件萃取確定性恢復膠囊，協助零盲讀重建上下文。

## 4. 紀律紅線

- 凍結交接時嚴禁為湊進度而草率寫入未驗證之半成品變更；應如實記載現場狀態後即刻交接。
- 唯讀沙盒無法執行 CLI 時，手動讀取 `handoff.md` 恢復上下文後須於具備寫權限時立即清理該暫態檔，避免日後阻斷 `aw.close` 或誤讀過期現場。
