---
name: auto
description: 針對決策已確認之計畫自動連續巡航多個步階與子計畫（aw.sub-plan）直至機器停靠門禁或計畫完結。僅於顯式輸入對應指令時觸發，嚴禁未授權主動連續推進。
---

# 自動連續巡航引擎 (Auto Continuous Cruiser)

本技能用於核心決策已拍板之計畫，在單一授權回合內沿 `plan.md` 時間軸（及授權之 `aw.sub-plan` 子計畫序列）連續推進步階，直至抵達機器停靠門禁或完結狀態；所有帳本、模板與門禁一律嚴格遵循 @{skill}("plan")。

## 1. 適用情境與排除邊界 (`B-Strict`)

- **適用前提**：僅於開發者顯式呼叫 @{skill}("auto")，且前置決策步階（如 `aw.discuss`）已完成簽核過關時啟動。
- **排除邊界**：
  - 核心需求、排除邊界或 `aw.discuss` 仍待釐清時，**嚴禁啟動**（須先完成對齊並 End Turn）。
  - 若僅需恢復中斷現場或消費 `handoff.md`，請改用 @{skill}("continue")。

## 2. 四大強制熔斷與零偽停靠鐵律 (Circuit Breakers)

連續巡航期間一旦觸發以下任一條件，**必須立即停止自動推進**：

1. **零臆測熔斷**：遇規格歧義、未定義邊界或遺漏決策時，嚴禁自行腦補，即刻停手向開發者確認。
2. **雙擊與越界熔斷（Two-Strike → @{skill}("discuss")）**：同一檢查、實作或驗證連續 2 次失敗，或發現變更超出授權範疇與外部契約時，立即停手轉入 @{skill}("discuss") 模式 B 執行 5-Whys 歸因。
3. **零偽停靠鐵律 (`Zero Fake-Stop Law`)**：**唯有 `@{task}("agents-workflow.plan_check")` 明確回報機器停靠態（`[WAITING_APPROVAL]` / `[PAUSED]`）或計畫進入 `IDLE` / `CLOSED`，始得宣告抵達驗收守門點並 End Turn**；嚴禁於驗證仍有錯誤、任務未完工或未執行 `plan check` 時自創「部分完成待收尾」之假停靠點（確遇瓶頸必須誠實轉入 @{skill}("discuss") 或 @{skill}("pause")），亦**嚴禁自行勾選人工簽核方塊**或擅自執行 `@{task}("agents-workflow.plan_archive")`。
4. **跨 `aw.sub-plan` 巡航硬停守門（含 `aw.batch` 批次授權例外）**：連續巡航父計畫下多個 `aw.sub-plan@<slug>#<NN>` 子計畫時，預設只要**任一子計畫觸及人工簽核停靠點（`[WAITING_APPROVAL]`）或熔斷條件，必須立即於該處硬停並 End Turn**，嚴禁擅自勾選子計畫人工簽核項或跳過未結案子計畫強推下一子計畫。
   - **批次授權例外（`aw.batch`）**：若父計畫採 `aw.batch` 且其 `aw.batch-plan`（`batch_blueprint.md`）已獲開發者勾選簽核授權批次巡航，各中繼子計畫**仍須 100% 跑通自身所有必要交付、門禁與實機驗證**，但可豁免中繼逐站人工 UX 停靠，統一收斂至父計畫 `aw.batch-review` 總驗收。巡航中遇異常或熔斷時，強制先做「阻斷評估」：**阻斷性（Blocking）**異常（影響後續子計畫契約、依賴或全局正確性）立即停手並轉入 @{skill}("discuss") 請示；**非阻斷性（Non-Blocking）**異常則登記至母計畫 `deferred_issues.md`（`DI-XX`）後跳過並繼續巡航剩餘子計畫（詳見 `@{path}("skill://plan/references/batch_plan.md")`）。

## 3. 連續巡航與門禁驗證迴圈

```markdown
auto 連續巡航檢核表：
- [ ] 步驟 1：檢閱下方 §4 註冊之所有領域連續推進規則；凡 §4 註冊有與當前工作流相符之領域手冊，**啟動巡航前強制先完整讀取**，再執行 `@{task}("agents-workflow.plan_status")` 與 `@{task}("agents-workflow.plan_check", detail="usage")` 鎖定活躍計畫與前沿序列
- [ ] 步驟 2：每進入一個前沿步階，強制先精讀該步階 `Guide:` 與 `refs.skills` 指向之所有規範或工具手冊，嚴格依契約落地並通過對應驗證
- [ ] 步驟 3：若前沿為 `aw.sub-plan@<slug>#<NN>`，切換至對應子計畫逐站巡航；預設遇子計畫 `[WAITING_APPROVAL]` 立即硬停（僅經已簽核 `aw.batch-plan` 授權之批次中繼子計畫適用規則 4 豁免與雙軌熔斷），待子計畫 `CLOSED` 後回父計畫 `plan check`
- [ ] 步驟 4：收尾前強制執行 `@{task}("agents-workflow.plan_check", detail="usage")`（帶 `--model`）確認確實停於 `[WAITING_APPROVAL]` / `[PAUSED]` 或 `IDLE` / `CLOSED`，輸出極簡抵達卡並 End Turn
```

> [!IMPORTANT]
> **領域手冊與 JIT `Guide:` 雙重守門**：啟動連續巡航前**必須先完整讀取 §4 已註冊且對應當前工作流之領域手冊**；進入每個 Step 前亦須完整讀取其 `Guide:` 與 `refs.skills` 指向之規範或工具手冊並確實通過全部驗證門禁，嚴禁跳讀、猜測指令或以空跑代替實測。

## 4. 領域連續推進規則

@{slot}("AUTO_DOMAIN_RULES")

## 5. 抵達守門點極簡狀態卡（強制 End Turn）

```markdown
### [AUTO] 連續巡航已抵達停靠守門點
- **活躍計畫**：`<plan_rel>`（`plan.md`）
- **已過站步階**：[列出本次經 `plan check` 驗證通過之步階清單]
- **當前停靠狀態**：[`[WAITING_APPROVAL]` / `[PAUSED]` / `IDLE` / `CLOSED` + 前沿步階與產出路徑]
- **待確認事項**：請確認驗收結果或指示後續流轉方向
```

## 常見踩坑指南 (Gotchas)

- **切勿未經顯式呼叫就主動連推多步**：常規互動下每完成關鍵節點應依 @{skill}("plan") End Turn，唯有顯式觸發 @{skill}("auto") 才啟用連續巡航。
- **切勿略過增量 `@{task}("agents-workflow.plan_check")` 到最後才一次檢查**：每過一站立即驗證可提早攔截佔位符缺漏、結構違規與防篡改漂移。
- **切勿為求連續綠燈而自行勾選人工簽核框或採用敷衍修補**：人工簽核框永遠保留給開發者；遇連續失敗必轉 @{skill}("discuss") 根因歸因。
