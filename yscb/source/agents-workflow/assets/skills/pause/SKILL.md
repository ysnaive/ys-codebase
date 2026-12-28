---
name: pause
description: 凍結當前計畫進度並於計畫目錄建立閱後即焚之 handoff.md 交接快照。僅於顯式輸入 @{skill}("pause") 或明確要求暫停並交接進度時觸發。
---

# 凍結進度與無縫交接快照 (Pause)

本技能用於中斷工作、結束對話或切換任務前，將現場狀態、未落盤共識與具體重啟步驟安全凍結至 `handoff.md`；帳本調度遵循 @{skill}("plan")，五段式高密度內容契約與 `PAUSED` 門禁詳見 `@{path}("skill://plan/references/handoff.md")`。

## 現場凍結執行檢核表

```markdown
pause 現場凍結檢核表：
- [ ] 步驟 1：執行 `@{task}("agents-workflow.plan_current")` 與 `@{task}("agents-workflow.plan_status")` 鎖定目標計畫（多計畫且無焦點時先向開發者確認）
- [ ] 步驟 2：執行 `@{task}("agents-workflow.plan_insert") aw.handoff --model "<Model>"`，依 `@{path}("skill://plan/references/handoff.md")` §2 五段式高密度契約寫入 `handoff.md`（清零佔位符）並跑 `@{task}("agents-workflow.plan_check", detail="usage")` 停駐 `PAUSED`
- [ ] 步驟 3：呈遞極簡凍結交接卡並立即 End Turn
```

### 步驟 1：鎖定目標計畫（多計畫防呆）
- 優先以 `@{task}("agents-workflow.plan_current")` 確認焦點；若回報 `none` 且 `@{task}("agents-workflow.plan_status")` 顯示多個進行中計畫，**嚴禁盲猜**，先向開發者確認目標計畫。切換工作區主焦點時用 `@{task}("agents-workflow.plan_set_active", detail="usage")`；若屬多對話平行操作非主計畫，**嚴禁搶動 `active_plan`**，改於下方 `plan insert` 與 `plan check` 直接顯式附帶 `-p <plan_rel>`。

### 步驟 2：插隊建檔與停駐 `PAUSED`
- 執行 `@{task}("agents-workflow.plan_insert") aw.handoff --model "<Model>"` 於前沿前插隊，精讀 `@{path}("skill://plan/references/handoff.md")` §2 按五要素高密度填實 `handoff.md`（必含未落盤之拆解清單／座標與精確重啟第 1 步），隨後跑 `@{task}("agents-workflow.plan_check", detail="usage")`（帶 `--model`）驗證合規並確認停駐 `PAUSED`。

### 步驟 3：呈遞極簡凍結交接卡（強制 End Turn）

```markdown
### [PAUSE] 現場上下文凍結完成
- **交接檔案**：`@{path}("aw.plans://")/<plan_rel>/handoff.md`（狀態：`PAUSED`）
- **凍結斷點**：[原中斷步階與簡短狀態]
- **重啟第 1 步**：[極精確的首個接手檔案或指令]
- **下次接手**：於新對話觸發 @{skill}("continue") 即可閱後即焚並無縫續作
```

## 常見踩坑指南 (Gotchas)

- **切勿在凍結時搶先偷寫未驗證之半成品**：如實凍結安全現場即可，勿為湊進度倉促改檔。
- **切勿略過 `@{task}("agents-workflow.plan_check")` 或將交接寫得空泛**：`handoff.md` 復工即物理刪除，未落盤清單／座標遺漏會迫使新對話重探，殘留佔位符則會阻斷 `@{task}("agents-workflow.plan_resume")`。
