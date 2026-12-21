---
name: pause
description: 凍結當前計畫進度並於計畫目錄建立閱後即焚之 handoff.md 交接快照。僅於顯式輸入對應指令或明確要求暫停並交接進度時觸發，嚴禁主動觸發。
---

# 凍結進度與無縫交接快照 (Pause)

本技能用於中斷工作、結束對話或切換任務前，將現場狀態、未落盤共識與具體重啟步驟安全凍結至 `handoff.md`，交接細節依循 [handoff.md](@{path}("skill://workflow-sop/references/handoff.md")) 與 @{skill}("workflow-sop")。

## 1. 核心目標：零斷層四問

確保接手之新對話或開發者光讀 `handoff.md` 即可於 10 秒內零疑問接軌，無須重新探勘整個專案：
1. 目前停駐在哪一個計畫與哪個前沿步階？
2. 哪些產物與子項已經完成，哪些改到一半或尚待驗證？
3. 本輪踩過什麼坑、有哪些絕不可誤觸的限制或已排除假設？
4. 下次重啟消費交接檔後的**第一個具體動作**（精確至目標檔案與指令）為何？

## 2. 現場凍結執行檢核表

```markdown
pause 現場凍結檢核表：
- [ ] 步驟 1：執行 `@{task}("agents-workflow.plan_current")` 與 `@{task}("agents-workflow.plan_status")` 鎖定目標計畫（多計畫且無焦點時先向開發者確認）
- [ ] 步驟 2：執行 `@{task}("agents-workflow.plan_insert") aw.handoff --model "<Model>"`，依五段式契約寫入 `handoff.md` 並執行 `@{task}("agents-workflow.plan_check", detail="usage")` 停駐於 Paused
- [ ] 步驟 3：呈遞極簡凍結交接卡並立即 End Turn
```

### 步驟 1：鎖定目標計畫（多計畫防呆）
- 優先透過 `@{task}("agents-workflow.plan_current")` 確認當前焦點；若回報 `none` 且 `@{task}("agents-workflow.plan_status")` 顯示多個進行中計畫，**嚴禁盲猜**，必先向開發者確認目標並以 `@{task}("agents-workflow.plan_set_active", detail="usage")` 鎖定。

### 步驟 2：插隊建檔與五段式高密度內容契約
- 執行 `@{task}("agents-workflow.plan_insert") aw.handoff --model "<Model>"` 於當前活躍前沿前插隊，依範本 `@{path}("template://handoff.tmpl.md")` 建立 `handoff.md`，並完整填入五項要素（清零佔位符與 HTML 註解）：
  1. **當前進度與已完成事實**：已落地完成之產物、子任務與通過驗證之範圍。
  2. **未完事項與中斷斷點**：精確標示中斷點、未結細項與暫存狀態。
  3. **踩坑與關鍵注意事項**：關鍵環境限制、已驗證之無效路徑與防呆紅線。
  4. **高密度上下文交接 (`Compressed Task Context`)**：凡本輪對話中已與開發者確認、但尚未寫入正式階段規格檔的具體拆解清單、歸戶映射、關鍵決策與已查明之檔案行號座標，必須高密度內嵌於此，**嚴禁只寫「已完成 N 項分析」之空泛摘要**。
  5. **下一次接手第 1 步 (`Concrete Restart Step 1`)**：寫明消費 `handoff.md` 後立即執行的首個檔案讀取或精確指令，嚴禁寫「繼續開發」等模糊表述。
- 完成後執行 `@{task}("agents-workflow.plan_check", detail="usage")`（帶入 `--model`）驗證合規並確認前沿停駐於 `Paused` 狀態。

### 步驟 3：呈遞極簡凍結交接卡（強制 End Turn）

```markdown
### [PAUSE] 現場上下文凍結完成
- **交接檔案**：`@{path}("workflow.plans://")/<plan_rel>/handoff.md`（狀態：`Paused`）
- **凍結斷點**：[原中斷步階與簡短狀態]
- **重啟第 1 步**：[極精確的首個接手檔案或指令]
- **下次接手**：於新對話觸發 @{skill}("continue") 即可閱後即焚並無縫續作
```

## 常見踩坑指南 (Gotchas)

- **切勿在凍結時搶先偷寫未驗證之半成品**：本技能職責為如實凍結安全現場，嚴禁為湊進度而倉促改動尚未測試的目標檔案。
- **切勿將上下文交接或重啟第 1 步寫得過於空泛**：`handoff.md` 於下次復工後會立即物理刪除，未落盤之關鍵清單與座標若未寫實，跨對話將被迫重探浪費大量上下文。
- **切勿略過 `@{task}("agents-workflow.plan_check")`**：未經門禁驗證的 `handoff.md` 若殘留佔位符，將導致新對話執行 `@{task}("agents-workflow.plan_resume")` 時被門禁阻斷。
