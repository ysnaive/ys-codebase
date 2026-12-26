# Phase 05：任務實作與偏差紀錄契約 (`code.p05`)

本手冊定義 `code.p05` 編碼實作階段之任務拆解、空間隔離與結構品質紀律、三級偏差處置回寫鐵律及過站守門規範。

```markdown
code.p05 執行檢核表：
- [ ] 1. 依 P04 依賴拓撲於 P05_task.md（或 P{XX}-{YY}_auto.md §5）建立 TASK-XX 清單
- [ ] 2. 遵循 CodeQualityStandards.md@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false) 與 standards-testing 依序實作源碼、Docstrings 與單元測試@{if.else}() 依序實作源碼與 Docstrings@{if.end}()，完成即勾選 [x]
- [ ] 3. 如實登錄偏差表；遇 Major 偏差回寫前置規格並標註「已回寫」，遇 Critical 立即停手轉 discuss
- [ ] 4. 全部 TASK 勾選 [x] 並執行 @{task}("agents-workflow.plan_check") 過站，呈遞極簡狀態卡後立即 End Turn
```

## 1. 產物載體與空間隔離紀律

- **載體**：逐項分檔寫 `P05_task.md`（範本 `@{path}("aw.template://P05_task.tmpl.md")`）；連續推進寫 `P{XX}-{YY}_auto.md` `§5`。尚有任何未勾選 `- [ ]` 任務時，`gate_p05` 維持 `IN_PROGRESS`。
- **源碼空間唯一真理**：100% 編輯專案源碼空間（`source/`），嚴禁手動塗改已安裝運行空間、第三方黑盒或編譯物化產物。
- **代碼品質與測試連鎖遵循**：
  1. 嚴守 `@{path}("aw.standard://CodeQualityStandards.md")` 四大防過度設計紅線與 `S1~S6` 法則（主幹階段管線化 `S1`、無狀態剝離且**零 1 行轉發殼** `S2`、同構合併保護 20% 差異不變量 `S3`、衛語句扁平化 `S4`）。
  2. 維護完整 Public API Docstrings 與 Why-Driven 動機註解；**嚴禁在生產源碼或 Docstring 留存 `FR-XX`、`EC-XX`、`DR-XX`、`REV-XX`、`D1`、`S1` 等計畫或審計編號**。
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)  3. 撰寫或修改測試前強制遵循 @{skill}("standards-testing")，依 `P02` 測試策略歸類落實子系統 1:1 歸戶、新增單元／邊界測試、實質副作用斷言與 `tearDown`/`try...finally` 沙盒零殘留。
@{if.else}()  3. 本專案未啟用自動化測試架構（`testing: off`），完成實作後執行專案建置／靜態檢查確保 0 錯誤。
@{if.end}()
@{if.begin}(config="agents-workflow-coding:subagents", value="auto")
- **正交職責平行委派**：局部單軸 Bug 修復由主代理內聯實作；僅當屬全新功能／新建模組或橫跨多模組／多類別正交邊界時，依 `@{path}("aw.standard://SubagentStandards.md")` 拆派知情實作子代理協作，主代理負責最終整合與全量驗證。
@{if.end}()

## 2. 實作偏差三級處置與回寫守門 (`gate_p05` `BACKPROP`)

| 偏差等級 | 判定條件 | 處置行動與守門硬要求 |
| :---: | :--- | :--- |
| **`Critical`** | 需求越界、架構翻盤或破壞全域相容性 | **立即停手**，執行 `@{task}("agents-workflow.plan_insert") aw.discuss@<topic>` 歸因重議；修正前置規格後於偏差列明確標註 **`已回寫`**。 |
| **`Major`** | 局部公開 API 簽名調整、新增模組內部依賴或例外契約變動 | **暫停推進**呈報開發者確認，回寫更新 `P02`/`P03`（或合併檔 `§2`/`§3`）後，於偏差列「處置方式與同步狀態」欄明確標註 **`已回寫`**。 |
| **`Minor`** | 內部私有命名微調、非介面層演算法實作細節調整 | 自主修正，並於實作偏差紀錄表如實留痕即可。 |

> [!IMPORTANT]
> **`BACKPROP` 守門硬檢核**：`gate_p05` 會掃描所有含 `Major` 或 `Critical` 之偏差列，若該列缺少 **`已回寫`** 字樣將直接 `FAIL` 退件，防止規格與代碼脫節。

@{slot}("CODE_P05_GUIDES")

## 3. Phase 05 結束 Checkpoint

確認全部 `TASK-XX` 勾選 `[x]`、靜態檢查無誤且 `@{task}("agents-workflow.plan_check")` 過站後，對話僅呈遞極簡狀態卡並**立即 End Turn**：

```markdown
### 🛠️ code.p05 任務實作已完成
- **產出文件**：`plans/{plan_name}/P05_task.md`（帳本：`plan.md`）
- **實作摘要**：完成 TASK `[N]` 項 / 偏差處置 `[無 / Minor N 項 / Major 已回寫]`
- **待確認事項**：編碼實作已完成，請問是否推進至 `code.p06`（自動化測試與驗收守門）？
```
