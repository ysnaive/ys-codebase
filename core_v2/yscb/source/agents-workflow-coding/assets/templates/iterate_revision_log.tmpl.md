# 特別授權高頻迭代紀錄書 (Iterate Revision Log)

> **建立日期**：[YYYY-MM-DD]  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 0. 特別授權聲明 (Special Authorization Scope)

本文件受開發者顯式授權啟動 `code.iterate` 高頻短循環源碼開發流程：
- **豁免範圍**：豁免 `code.p01`~`code.p05` 重型前置規格書撰寫與 `aw.revision` 百行（`<= 100 LOC`）修訂上限。
- **強制底線**：全程維持「零臆測（Zero Speculation）」、「零敷衍修補（Zero Shallow Patches）」、第一方架構邊界隔離與@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)實機回歸測試紀律；高頻迭代結束後直通 `code.p06`（全量 `REV-XX` 追溯測試與開發者簽核）@{if.else}()建置／靜態檢查與手測留痕紀律；高頻迭代結束後直通 `code.p06`（建置／手測驗收與開發者簽核）@{if.end}()及 `code.p07`（雙層文檔對齊結案）。
- **授權範圍與目標**：[待填寫：經開發者顯式授權之高頻短循環開發範疇與排除邊界]

---

## 1. 短循環迭代紀錄 (Short-Cycle Iterations)

> 每輪短循環依下列格式遞增追加紀錄（由 `gate_iterate_dev` 檢核至少一節且三欄均不可留空）：
>
> ```markdown
> ### [REV-01] <短循環目標>
> - **異動檔案**：逐項列出修改之檔案路徑
> - **變更摘要**：條列具體變更內容與設計意圖
> - **實機驗證結果**：實機執行之驗證指令、通過摘要或客觀證據
> ```

[待填寫：依輪次遞增追加 `### [REV-01]` 等短循環實證紀錄]

---

## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)

> **停靠守門**：高頻迭代進行中請保持下方核取方框為未勾選 `- [ ]`，可持續於 `§1` 遞增追加 `### [REV-XX]` 紀錄；待開發者明確確認高頻迭代結束後再勾選 `- [x]`，並執行 `@{task}("agents-workflow.plan_check")` 推進至 `code.p06` 進行@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)全量 `REV-XX` 追溯驗收@{if.else}()建置／手測驗收@{if.end}()。

- [ ] 開發者確認高頻迭代結束，進入 code.p06 驗收
