---
name: workflow-batch
description: 啟動長任務批次自治工作流（藍圖與授權簽核 → 動態插隊多項子計畫自治巡航 → 統一總驗收與延後項裁決）。觸發情境：需將大型長任務拆分為 3~10+ 個子計畫批次推進、統一收斂驗收與處理非阻斷延後項時。
---

# 長任務批次自治工作流薄卡 (`aw.batch`)

本薄卡為 `aw.batch`（雙錨點 `aw.batch-plan` → 動態插隊 `aw.sub-plan@...` → `aw.batch-review`）之快速入口；計畫容器決策與 `plan.md` 帳本規則一律遵循 @{skill}("plan")。

## 適用時機

- **適用**：需拆解為 **3~10+ 個子計畫**（跨多模組、多階段或多類別批次清理／重構／交付），希望先一次性拍板藍圖與豁免規則，再交由 @{skill}("auto") 自治巡航各子計畫、最後統一總驗收之大型長任務。
- **排除**：單一步驟即可完結之微調改用 `aw.revision`；僅需單一流程無須拆子計畫之任務，直接選用對應領域工作流即可。

## 核心紅線與前置條件

1. **先藍圖簽核、後過站插隊**：`aw.batch-plan` 須於 `batch_blueprint.md` 列出所有子計畫拆解、依賴順序與雙軌熔斷規則並停靠 `[WAITING_APPROVAL]`；獲開發者勾選簽核後，**先執行 `@{task}("agents-workflow.plan_check")` 過站將前沿推至 `aw.batch-review`**，再執行 `@{task}("agents-workflow.plan_insert") aw.sub-plan@<s1> ...` 插隊至 `aw.batch-review` 之前。
2. **中繼豁免但零放水**：各子計畫依各自需求自治選用合適工作流，**仍須 100% 完成自身交付、門禁與實機驗證**，僅豁免中繼逐站人工停靠；嚴禁三層嵌套（子計畫內不可再掛 `aw.sub-plan`）。
3. **阻斷／非阻斷雙軌熔斷**：巡航遇異常先評估影響——**阻斷性（Blocking）**立即停手並轉入 @{skill}("discuss") 請示；**非阻斷性（Non-Blocking）**登記至母計畫 `deferred_issues.md`（`DI-XX`），跳過該非阻斷問題並正常收斂子計畫至 `CLOSED` 後續推剩餘子計畫，留待 `aw.batch-review` 統一裁決。
4. **唯一最終總驗收**：全體子計畫結案後進入 `aw.batch-review`，於 `batch_summary.md` 彙整交付成果並逐筆呈遞 `deferred_issues.md` 處置建議，停靠 `[WAITING_APPROVAL]` 等待開發者最終拍板。

## 啟動與推進方式

1. 依 @{skill}("plan") 判定容器後啟動：
   - 新建計畫：`@{task}("agents-workflow.plan_new") <slug> -s aw.batch --model "<Model>"`
   - 既有計畫原地銜接：`@{task}("agents-workflow.plan_add") aw.batch --model "<Model>"`
2. 進入前沿前精讀 `Guide:`（`@{path}("skill://plan/references/batch_plan.md")` → 獲開發者藍圖簽核並顯式啟動 @{skill}("auto") 巡航各子計畫 → `@{path}("skill://plan/references/batch_review.md")`），每站以 `@{task}("agents-workflow.plan_check")` 驗證推進。

## 常見踩坑指南 (Gotchas)

- **切勿在 `aw.batch-plan` 過關後忘記 `plan insert aw.sub-plan@...` 就直推 `aw.batch-review`**：`aw.batch-review` 門禁會驗證 `plan.md` 至少存在 1 個 `aw.sub-plan` 實例，空批總驗收會直接被退件。
- **切勿將阻斷性契約／依賴錯誤塞進 `deferred_issues.md` 硬推**：凡會導致後續子計畫建立在錯誤前提或失敗基線上的異常均屬 Blocking，必須立即停手請示。
- **切勿在子計畫內再次插隊 `aw.sub-plan`**：系統強制維持最多兩層（父計畫 → `sub_XX`），三層嵌套會被引擎直接拒絕。
