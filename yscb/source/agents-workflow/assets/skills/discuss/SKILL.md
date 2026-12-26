---
name: discuss
description: 執行尚未建立 Plan 前之純對話需求釐清協議，以及進行中計畫遇阻熔斷（Two-Strike / Scope Creep / Breaking Change）之 5-Whys 歸因與範疇保護。觸發情境：顯式呼叫、起手或轉折需先對齊需求邊界、連續 2 次失敗、或變更觸及未授權邊界與契約衝突時。
---

# 對話需求釐清與遇阻歸因協議 (`discuss`)

統管「尚未建立 Plan 時的純對話需求釐清（模式 A）」與「遇阻熔斷歸因（模式 B）」；若討論需於計畫容器內落檔固化為 `discuss_<topic>.md`，改依 `@{path}("skill://plan/references/discuss.md")` 與 @{skill}("plan") 辦理。

## 1. 雙模分流協議

| 模式 | 觸發情境 | 起手動作與聚焦 |
| :--- | :--- | :--- |
| **模式 A：純對話釐清**<br>*(未建 Plan 前之籠統對齊)* | 新需求起手對齊、目標抽象或邊界未明，或要求先討論再立項 | **不急建空 `plans/` 容器**，於對話中依零臆測、相依序貫與五軸視角精準釐清，拍板後再接軌 @{skill}("plan")（討論龐雜確需落檔始以 `plan new <slug> -s aw.discuss` 或 `plan add aw.discuss` 辦理） |
| **模式 B：遇阻熔斷**<br>*(異常歸因與範疇保護)* | **Two-Strike**（同問題連敗 2 次）、**Scope Creep**（觸及未授權範疇）或 **Breaking Change**（破壞外部契約） | **即刻停手**；已有活躍計畫則 `@{task}("agents-workflow.plan_insert") aw.discuss@<topic> --model "<Model>"`，依由近及遠排查 + 5-Whys + 盲眼探索 + 三大範疇出口呈遞歸因卡 |

> **排除邊界**：初次遇到明確單行筆誤且可立即精準修正時無須啟動模式 B。

## 2. 模式 A：純對話釐清與拍板出口

1. **釐清原則與五軸視角**：遵循核心原則「零臆測與相依序貫」，僅針對存在真實歧義或風險之維度精準提問（依問題性質自由採開放追問、具體選項或候選對比，不硬套單一格式；完整五軸防放水探針見 `@{path}("skill://plan/references/discuss.md")` §2，核心必鎖定**顯式排除邊界 `Out-of-Scope`**）。
2. **硬停與拍板後出口接軌 (Exit Handoff)**：
   - 未獲明確拍板前嚴禁修改業務檔案，提問後立即 **End Turn**。
   - **進入正式交付出口**：純對話拍板啟動交付時，**動手改檔前必先載入 @{skill}("plan") 立項並固化 `DR-01..NN`**（原在容器 `aw.discuss` 步階則先勾 `[x]` 跑 `plan check` 過站再 `plan add` 交付流）。
   - **中場授權 @{skill}("auto") 硬接軌**：若拍板同時顯式授權 @{skill}("auto")，**嚴禁簡化為直接改檔**，必先完整讀取 @{skill}("auto")（含 §4 領域手冊）與 @{skill}("plan")，並於 `plan new/add/check` 附加 `--auto` 啟動巡航。

## 3. 模式 B：遇阻熔斷（由近及遠排查、5-Whys 與三大出口）

- **排查優先級（未排除近端前嚴禁歸咎外部黑盒）**：`① 當前本體工作目標（內部邏輯／狀態／邊界）` → `② 呼叫端傳參、組態與執行時序` → `③ 外部黑盒或下游依賴（附可重現證據呈報，嚴禁私改黑盒）`。

```markdown
discuss 模式 B 歸因檢核表：
- [ ] 1. 立即停手；已有活躍計畫時執行 `@{task}("agents-workflow.plan_insert") aw.discuss@<topic> --model "<Model>"` 收集現場與 5-Whys 根因
- [ ] 2. 跨多子系統或陷入錨定時，依 `@{path}("aw.standard://BlindSubagentStandards.md")` 派發唯讀盲眼探索
- [ ] 3. 擬定 2~3 種候選方案（含三大範疇出口），輸出 §4 歸因卡並立即 End Turn
- [ ] 4. 獲拍板後將 DR-XX 寫入 `discuss_<topic>.md`、回填受影響前置產物並跑 `@{task}("agents-workflow.plan_check", detail="usage")`
```

- **次要衍生問題三大範疇出口**：① 擴充當前計畫標準修復、② 維持原範疇另立計畫／`aw.sub-plan@<slug>`、③ 獲明確同意後轉記 @{skill}("todo") 或 @{skill}("roadmap")。

## 4. 模式 B 遇阻歸因討論卡（強制 End Turn）

```markdown
### [!] discuss 遇阻歸因與範疇請示卡（模式 B）
- **觸發脈絡**：[範疇越界 / 連續 2 次失敗 / 契約破壞]
- **現場與 5-Whys 根因**：[報錯現場與根因歸納]
- **候選方案與排除邊界**：
  1. **方案 A（推薦）**：[簡述]（影響：[小/中/大]，取捨：[簡述]）
  2. **方案 B**：[簡述]（影響：[小/中/大]，取捨：[簡述]）
- **待確認事項**：請裁定修復方案或三大範疇出口；拍板後將固化 DR-XX 並回填推進
```

## 常見踩坑指南 (Gotchas)

- **純對話拍板切勿跳過 @{skill}("plan") 與 @{skill}("auto") 直接改檔**：中場獲准 @{skill}("auto") 必先讀 @{skill}("auto") 並以 `--auto` 立項再動手。
- **切勿漏做上游產物回填**：模式 B 產生新 `DR-XX` 改變既定規格時，必同步更新受影響前置文件再跑 `plan check`。
