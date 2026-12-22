---
name: auto
description: 針對需求與決策已確認之計畫自動連續推進多個工作流步階直至人工驗收守門。僅於顯式輸入對應指令時觸發，嚴禁未授權主動連續推進。
---

# 自動連續推進引擎 (Auto Continuous Execution)

本技能用於核心決策已確認之計畫，在單一授權回合內跳過中間常規確認點，依 `changelog.md` 步階連續推進至最終人工驗收守門點；所有產物格式與門禁皆嚴格遵循 @{skill}("workflow-sop")。

## 1. 適用情境與排除邊界

- **適用前提**：僅於開發者顯式觸發 @{skill}("auto")，且前置決策步階（如 `aw.discuss`）已完成簽核並過關時啟用。
- **排除邊界**：
  - 核心需求或 `aw.discuss` 仍處於待釐清狀態時，**嚴禁啟動**（須先完成對齊並 End Turn）。
  - 若僅需恢復中斷現場或消費 `handoff.md`，請改用 @{skill}("continue")。

## 2. 三大強制熔斷防線 (Circuit Breakers)

連續推進過程中若觸發以下任一條件，**必須立即停止自動推進**：

1. **零臆測熔斷**：遇規格歧義、未定義邊界或遺漏決策時，嚴禁自行腦補，即刻暫停提問。
2. **雙擊與越界熔斷（Two-Strike → `discuss`）**：同一檢查、實作或驗證連續 2 次失敗，或發現變更超出授權範疇與外部契約時，立即停手轉入 @{skill}("discuss") 執行 5-Whys 歸因。
3. **人工驗收守門絕對阻斷與零偽停靠鐵律**：唯有自動化驗證全數通過且 `@{task}("agents-workflow.plan_check")` 明確回報人工停靠態（如 `[WAITING_APPROVAL]`）或全步階完成，始得宣告抵達驗收守門點並 End Turn；**嚴禁於測試／建置仍有錯誤或未執行 `plan check` 時自創「部分完成待收尾」之假停靠點**（遇實作或測試瓶頸必須誠實轉入 @{skill}("discuss") 或 @{skill}("pause")），亦嚴禁自行勾選開發者簽核項或擅自執行 `@{task}("agents-workflow.plan_archive")`。

## 3. 批次推進與門禁驗證迴圈

```markdown
auto 連續推進檢核表：
- [ ] 步驟 1：執行 `@{task}("agents-workflow.plan_status")` 與 `@{task}("agents-workflow.plan_check", detail="usage")` 確認當前活躍計畫與可連續推進之步階序列
- [ ] 步驟 2：每進入一個前沿步階，依 `Guide:` / `Output:` 即時讀取對應參考手冊與範本，精實落檔並避免重複傾倒
- [ ] 步驟 3：修改測試或執行自動化驗證回歸前，若專案配置有測試規範技能須先讀取其執行指令與宿主規則（嚴禁猜測測試指令或以空跑 0 測試代替真實回歸）；完成所有程式碼、受影響測試遷移與全量回歸（0 Error / 0 Warning）後，於收尾前**強制執行 `@{task}("agents-workflow.plan_check", detail="usage")`（帶入 `--model`）**確認前置步階全數 `[x]` 且前沿確實停於 `[WAITING_APPROVAL]`（遇 `FAIL`、`IN_PROGRESS` 未完工或 `ANTI_TAMPER` 必須立即修復，嚴禁跳檢交卷）
- [ ] 步驟 4：僅於步驟 3 通過後輸出極簡抵達卡並立即 End Turn
```

## 4. 領域連續推進規則

@{slot}("AUTO_DOMAIN_RULES")

## 5. 抵達守門點極簡狀態卡（強制 End Turn）

```markdown
### [AUTO] 連續推進已抵達驗收守門點
- **活躍計畫**：`<plan_rel>`（`changelog.md`）
- **已過站步階**：[列出本次 `plan check` 通過之步階清單]
- **當前停駐前沿**：[待人工驗收步階與產出檔案路徑]
- **待確認事項**：請確認驗收結果或指示後續流轉方向
```

## 常見踩坑指南 (Gotchas)

- **切勿在未經顯式要求下主動連推多步**：一般狀態下每完成一項關鍵產物須依 @{skill}("workflow-sop") End Turn，唯有明確呼叫 @{skill}("auto") 才允許跨步連續推進。
- **切勿略過 `@{task}("agents-workflow.plan_check")` 到最後才一次檢查**：增量驗證能及早攔截範本缺漏、殘留佔位符與前置修改漂移，避免滾雪球式返工。
- **切勿為求連續綠燈而採用敷衍修補**：遇連續失敗必走 @{skill}("discuss") 根因歸因，嚴禁吞錯、偽造通過或放寬既有驗證條件。
