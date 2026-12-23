---
name: auto
description: 針對決策已確認之計畫自動連續巡航多個步階與子計畫直至機器停靠門禁或計畫完結。僅於顯式輸入 @{skill}("auto") 時觸發，嚴禁主動觸發。
---

# 自動連續巡航引擎 (Auto Continuous Cruiser)

本技能用於核心決策已拍板之計畫，在單一授權回合內沿 `plan.md` 時間軸（及授權之 `aw.sub-plan` 子計畫序列）連續推進步階，直至抵達機器停靠門禁或完結狀態；所有帳本、模板與門禁一律嚴格遵循 @{skill}("plan")。

## 1. 適用情境與排除邊界

- **適用前提**：僅於開發者顯式呼叫 @{skill}("auto")，且前置決策步階（如 `aw.discuss`）已完成簽核過關時啟動。
- **排除邊界**：
  - 核心需求、排除邊界或 `aw.discuss` 仍待釐清時，**嚴禁啟動**（須先完成對齊並 End Turn）。
  - 若僅需恢復中斷現場或消費 `handoff.md`，請改用 @{skill}("continue")。

## 2. 四大熔斷與零偽停靠鐵律 (Circuit Breakers)

連續巡航中遇以下任一條件須立即停手（避免基於錯誤假設連鎖返工或跳過人工把關）：

1. **零臆測熔斷**：規格歧義或邊界未定義時不腦補，立即提問確認。
2. **雙擊與越界熔斷（Two-Strike → @{skill}("discuss")）**：同一檢查／實作／驗證連敗 2 次，或改動超出授權範疇與外部契約時，轉入 @{skill}("discuss") 模式 B 做 5-Whys 歸因。
3. **零偽停靠鐵律**：僅當 `@{task}("agents-workflow.plan_check")` 回報 `[WAITING_APPROVAL]` / `[PAUSED]` / `IDLE` / `CLOSED` 始得宣告抵達停靠並 End Turn；禁止驗證未過即自創假停靠點、禁止擅跑 `@{task}("agents-workflow.plan_archive")`，亦禁止未獲授權代勾人工簽核框（唯有下文規則 4 之 `aw.batch` 已簽核藍圖預授權之中繼子計畫，或開發者明示免測之計畫，方可勾選 `[跳過/免測]` 續推）。
4. **跨 `aw.sub-plan` 硬停與 `aw.batch` 批次例外**：巡航多個 `aw.sub-plan@<slug>#<NN>` 時，預設任一子計畫觸及 `[WAITING_APPROVAL]` 即硬停並 End Turn。唯有採 `aw.batch` 且 `aw.batch-plan`（`batch_blueprint.md`）已獲開發者簽核授權時，中繼子計畫可豁免逐站人工 UX 停靠（但仍須 100% 跑通自身交付、門禁與實機驗證），統一收斂至 `aw.batch-review`；遇異常須先做阻斷評估——**Blocking**（影響後續子計畫契約／依賴／正確性）立即停手轉 @{skill}("discuss")，**Non-Blocking** 登記至母計畫 `deferred_issues.md`（`DI-XX`）後跳過續推（詳見 `@{path}("skill://plan/references/batch_plan.md")`）。

## 3. 連續巡航檢核表

```markdown
auto 巡航檢核表：
- [ ] 1. 先跑 `@{task}("agents-workflow.plan_status")` 與 `@{task}("agents-workflow.plan_check", detail="usage")` 鎖定活躍計畫與當前工作流，再讀取下方 §4 對應之領域手冊
- [ ] 2. 每進前沿步階先讀其 `Guide:` 與對應技能（採用 §4 合併載體軌道時改依該手冊），確實落地產物與實機驗證（不猜指令、不空跑充數）
- [ ] 3. 遇 `aw.sub-plan` 切換至子計畫巡航（預設遇 `[WAITING_APPROVAL]` 硬停；僅簽核後之 `aw.batch` 適用規則 4 豁免），子計畫 `CLOSED` 後回父計畫過站
- [ ] 4. 結束前跑 `@{task}("agents-workflow.plan_check", detail="usage")`（帶 `--model`）確認機器停靠態，輸出極簡抵達卡並 End Turn
```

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
- **切勿略過增量 `@{task}("agents-workflow.plan_check")` 到最後才一次檢查（除非採用 §4 顯式核准之合併載體單次檢核軌道）**：分檔推進時每過一站立即驗證，提早攔截佔位符與結構違規。
- **切勿未獲授權即自行勾選人工簽核框或採用敷衍修補**：除規則 4 之 `aw.batch` 藍圖預授權／開發者明示免測外，人工簽核框一律保留給開發者；遇連續失敗必轉 @{skill}("discuss") 根因歸因。
