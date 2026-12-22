# 單步快速迭代契約 (`aw.revision`)

本手冊定義通用 `aw.revision` 步階之適用邊界、雙軌存在型態、熔斷升級條件、多輪收斂規則與過站門禁。

## 1. 載體、適用邊界與強制升級熔斷

- **載體**：計畫目錄下之 `revision_log.md`（範本 `@{path}("template://revision_log.tmpl.md")`），由 `@{task}("agents-workflow.plan_new")` / `@{task}("agents-workflow.plan_add")` / `@{task}("agents-workflow.plan_insert")`（帶 `aw.revision`） 自動配發遞增 `### [REV-0N]` 獨立修訂節。
- **適用邊界**：需求明確、單步可控、無須重型多階段規格拆解之表層微調、文案潤飾、靜態參數調整或受控小幅迭代。
- **強制升級熔斷**：執行中一旦發現變更超出單步可控範疇、觸及核心架構／跨模組依賴或破壞既有外部契約，**必須立即停手**，觸發 @{skill}("discuss") 並請示升級：
  - 獨立計畫：透過 `@{task}("agents-workflow.plan_add") <正式工作流>` 原地銜接完整流程，或將已完成小修結算後另立計畫。
  - 附掛修訂：嚴禁於已結案舊目錄強塞大型新流程，應將已完工微調結算過關後另開新計畫或新 `sub_XX`。

@{slot}("WORKFLOW_REVISION_GUIDES")

## 2. 雙軌存在型態與收斂／重開鐵律

- **獨立快速迭代計畫**：透過 `@{task}("agents-workflow.plan_new") <slug> -s aw.revision` 建立，適合單步獨立修訂。
- **既有計畫追加修訂**：於進行中或剛收尾之既有計畫透過 `@{task}("agents-workflow.plan_add") aw.revision` 追加新 `[REV-0N]` 條目，保留完整審計鏈。
- **同條目多輪收斂**：若針對同一 `[REV-0N]` 主題進行多輪來回打磨，**直接原地更新該條目為最終摘要**，嚴禁將微調過程記成冗長流水帳。
- **後續再次修訂**：需追加新一輪修訂時，執行 `@{task}("agents-workflow.plan_add") aw.revision` 自動生成下一個 `[REV-0N]` 節，勿覆寫已驗過之歷史修訂節（防觸發 `ANTI_TAMPER` 退回）。

## 3. 過站門禁與執行步驟

1. 原地完成目標異動，於對應 `### [REV-0N]` 節內完整填寫所有欄位（變更動機與範圍、異動檔案清單、實測驗證紀錄），**嚴禁留空欄位或殘留佔位符**。
2. 完成實測或靜態檢查驗證後，勾選該節核取方塊 `- [x]`，並執行 `@{task}("agents-workflow.plan_check")` 驗證合規並過站。

## 4. 極簡修訂完成卡（強制 End Turn）

```markdown
### [REV] aw.revision 修訂完成
- **產出文件**：`revision_log.md`、`changelog.md`
- **修訂摘要**：[[REV-0N] 1~2 行變更內容與驗證結果]
- **異動清單**：[關鍵異動檔案路徑]
- **待確認事項**：`@{task}("agents-workflow.plan_check")` 已通過；請問是否繼續追加修訂或進行歸檔結案？
```
