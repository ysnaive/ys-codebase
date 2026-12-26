# Phase 06：自動化測試與實機驗收守門契約 (`code.p06`)

本手冊定義 `code.p06` 雙重驗收守門、完整追溯鏈核驗、增量微觀收斂、支柱三 Pre-UX 冷眼盲審、`§3` 二元簽核及業務測試與表層修訂分界引導。

```markdown
code.p06 執行檢核表：
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- [ ] 1. 遵循 standards-testing 與 CodeQualityStandards.md，補齊新增測試並跑通受影響子系統全量回歸（守門 ①）
- [ ] 2. 完成測試衛生自檢與增量 git diff 微觀無損收斂（守門 ②：無碎片檔／空殼斷言／墓碑／轉發殼／工單註解／殘留檔）
- [ ] 3. 填妥 P06_test_plan.md §1（鎖定完整追溯鏈：code.full 為 DR-XX -> FR/EC/NFR -> ADR -> TASK-XX -> FT/ET/RT；code.iterate 為 REV-XX -> FT/ET/RT）與 §2（實機 Passed 紀錄），並完成 Pre-UX 審查
@{if.else}()- [ ] 1. 遵循 CodeQualityStandards.md 完成建置／靜態檢查（0 錯誤）與增量 git diff 微觀無損收斂（無轉發殼／工單註解／死代碼／殘留檔）
- [ ] 2. 填妥 P06_test_plan.md §1（建置與手測核對項目）與 §2（建置／靜態檢查實證摘要），並完成 Pre-UX 審查
@{if.end}()
- [ ] 4. 保留 §3 未勾選 - [ ]，執行 @{task}("agents-workflow.plan_check") 停靠 WAITING_APPROVAL 並呈遞驗收回報卡後立即 End Turn（獲 `aw.batch-plan` 預授權免逐站人工 UX 停靠之中繼子計畫，於自動化與實機驗證通過後標註 `[跳過/免測]` 過站續行）
```

## 1. 雙重驗收守門與 `gate_p06` 硬檢核

- **載體**：`P06_test_plan.md`（範本 `@{path}("aw.template://P06_test_plan.tmpl.md")`）。
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- **守門 ①（補測與子系統回歸全綠）**：透過 `@{locale}("agent_tool.run_command")` 跑過依測試策略歸類補齊之新增案例（`code.full` 依 `P02` 歸類對齊 `FR/EC/NFR`；`code.iterate` 依實作影響歸類對齊 `REV-XX`）與所有受影響子系統完整回歸測試（100% Passed）；同一錯誤連續 2 次修復失敗或破壞 API 簽名時，**強制停手觸發 @{skill}("discuss")**。
- **守門 ②（測試衛生與增量 Diff 微觀收斂）**：逐項核對 @{skill}("standards-testing") 四項衛生清單，並在全綠回歸保護傘下檢視本次 `git diff`，清除新增之 `S2` 1 行轉發殼、`S3` 重複骨架、`S4` 深層巢狀與工單編號註解；部署或物化同步後禁無意義重複跑同一套測試。
- **`gate_p06` 四道剛性檢核**：
  1. **完整追溯鏈核驗**：`§1` 至少含一項 `FT-XX`、`ET-XX` 或 `RT-XX` 案例，且 100% 覆蓋 `P01` 全部活躍 `FR/EC/NFR` ID（`DR-XX -> FR/EC/NFR -> ADR -> TASK-XX -> FT/ET/RT`）或 `code.iterate-dev` 全部活躍 `REV-XX` ID（`REV-XX -> FT/ET/RT`）；漏列即觸發 `TRACEABILITY` 退件。
  2. `§2` 實測紀錄狀態欄須至少有一筆 `Passed`/`PASS` 且**零未解決之 `Pending`/`Failed`/`Fail`/`Error`**（否則觸發 `TEST_EXECUTION` 退件）；**實測摘要須原樣貼出每次測試命令末行原文（嚴禁心算合併通過數或隱匿初跑失敗），改動生產碼後若僅跑局部復驗須明註復驗範圍**。
  3. `§1` 與 `§2` 不可有未勾選項目（`UNCHECKED_ITEM`）。
  4. `§3` 未勾選 `- [ ]` 時自動停駐 `IN_PROGRESS`（`WAITING_APPROVAL`）等待人工簽核；勾選 `- [x]` 時**同一行必須明載 `[測試通過]` 或 `[跳過/免測]`**（否則觸發 `UX_VERDICT` 退件）。
@{if.else}()- **無自動化測試模式（`testing: off`）**：完成建置／靜態檢查與 `git diff` 微觀無損收斂（清除新增之 `S2` 轉發殼、`S3` 重複骨架、`S4` 深層巢狀與工單註解）；`gate_p06` 豁免自動化 `FT/ET/RT` 與 `§2 Passed` 檢查，專責守門 `P06` 結構與 `§3` 人工／UX 二元簽核（`[測試通過]` 或 `[跳過/免測]`）。
@{if.end}()

## 2. 支柱三：Pre-UX 冷眼靜態審查 (Pillar 3 Fresh-Eyes Review)

向開發者請求人工／UX 驗收前，強制完成三類硬契約檢查（① 敷衍修補@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)／`standards-testing` 六鐵律@{if.end}()／`CodeQualityStandards.md` 紅線、② `P01`/`P03` 或 `REV-XX` 契約遺漏、③ Docstring 與架構契約缺口；禁報主觀命名微調，無硬傷回傳 `REVIEW_STATUS: PASSED`）：
@{if.begin}(config="agents-workflow-coding:subagents", value="auto")
- **結構影響分流**：全新功能／新建模組或跨模組／跨類別正交變更，優先依 `@{path}("aw.standard://BlindSubagentStandards.md")` 與 @{skill}("blind-subagent") 派發**唯讀盲審子代理**靜態審查（嚴禁實機跑測，僅以唯讀工具與 `git status --short` / `git diff HEAD` 核查）；明確局部單軸 Bug 修復由主代理內聯完成三類硬契約自檢。
@{if.elif}(config="agents-workflow-coding:subagents", value="manual")
- **內聯自檢與按需盲審**：預設由主代理內聯完成三類硬契約自檢；若開發者顯式指定或屬高風險跨模組變更，可呼叫 @{skill}("blind-subagent") 靜態審查（見 `@{path}("aw.standard://BlindSubagentStandards.md")`）。
@{if.else}()
- **內聯冷眼自檢**：由主代理於主視窗對照 `git status --short` 與 `git diff HEAD` 逐項完成上述三類硬契約靜態自檢。
@{if.end}()

## 3. §3 二元簽核與「先結案、後修訂」分流引導

- **嚴禁代理自行簽核**：單案預設留 `- [ ] 待驗收`（**勿留 `[Pending]`**，避免被佔位符門禁退件）等待開發者確認；獲回覆後依實情勾選 `- [x]` 並精確標記 **`[測試通過]`**（實機確認符合預期）或 **`[跳過/免測]`**（開發者指示免測或母計畫批次預授權 `aw.batch-plan`），**嚴禁將 `[跳過/免測]` 偽標為 `[測試通過]`**。開發者回覆驗收通過或免測僅代表通過 `code.p06`，絕不包含授權升版或發布之意圖。
- **表層微調主動分流**：若核心業務行為已無誤，反饋轉向 UI/UX/DX 文案、排版或靜態參數微調，應主動提問是否先依序完成後續結案步階（至 `code.p07`）後，再於計畫進入 `IDLE` 態（`aw.close` 前）以 `@{task}("agents-workflow.plan_add") aw.revision` 處理後續打磨。

@{slot}("CODE_P06_GUIDES")

## 4. Phase 06 結束 Checkpoint

```markdown
### 🧪 code.p06 測試驗證回報（待開發者驗收簽核）
- **產出文件**：`plans/{plan_name}/P06_test_plan.md`（自動化全綠 / §3 待簽核；帳本：`plan.md`）
- **測試摘要**：單元／邊界 `[N]` 項全綠、子系統回歸 100% Passed、Pre-UX 審查通過
- **手動／UX 驗收項目**：[條列操作步驟與預期結果；無則填「無」]
- **待確認事項**：請確認驗收裁定（`[測試通過]`／`[跳過/免測]`／退回修訂）以及 **`code.p07` 完成後是否直接掛載 `aw.close` 結案**（否則維持 `IDLE` 供後續迭代）？
```
