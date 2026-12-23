# 單步快速迭代與受控修訂契約 (`aw.revision`)

本手冊定義通用 `aw.revision` 步階之三大使用角色、強制升級熔斷、多輪收斂規則與過站門禁；所有計畫調度皆遵循 @{skill}("plan")。

## 1. 載體、三大適用角色與強制升級熔斷

- **載體**：計畫目錄下之 `revision_log.md`（範本 `@{path}("template://revision_log.tmpl.md")`），由 `@{task}("agents-workflow.plan_new")` / `@{task}("agents-workflow.plan_add")` / `@{task}("agents-workflow.plan_insert")`（帶 `aw.revision[@<topic>]`）自動配發遞增實例鍵 `#01` / `#02`（帳本記為 `aw.revision[@<topic>]#<NN>`）並追加 `### [REV-<NN>]` 獨立修訂節。
- **三大適用角色**：
  1. **獨立小修**：透過 `@{task}("agents-workflow.plan_new") <slug> -s aw.revision[@<topic>]` 建立，處理需求明確、單步可控之局部修訂、文案潤飾或靜態參數調整。
  2. **調研間受控小實驗**：於 `aw.research` 進行中若須對工作區實物進行受控小幅驗證實驗（超出純 `poc/` 隔離範圍），顯式透過 `@{task}("agents-workflow.plan_insert") aw.revision@<exp>` 留痕執行，嚴禁於調研步階偷改本體資產。
  3. **交付後微調**：於尚未歸檔之既有計畫（包含 `IDLE` 或剛收尾待驗收之計畫）透過 `@{task}("agents-workflow.plan_add") aw.revision[@<topic>]` 追加新一輪微調條目，保留完整審計鏈。
- **強制升級熔斷**：執行中一旦發現變更超出單步可控範疇、觸及核心架構／跨模組依賴或破壞既有外部契約，**必須立即停手**，轉入 @{skill}("discuss") 評估升級；獲開發者拍板後，若當前未過站之 `aw.revision` 前沿需作廢升級，先經授權以 `@{task}("agents-workflow.plan_override") --skip` 解除阻塞前沿，再以 `@{task}("agents-workflow.plan_add") <正式工作流>` 銜接（注意：若目標工作流與 `aw.revision` 共用不同格式之 `revision_log.md`，或屬另一獨立主題，應改為另立新計畫或 `aw.sub-plan@<slug>` 以免檔名與 `ANTI_TAMPER` 衝突）。

@{slot}("WORKFLOW_REVISION_GUIDES")

## 2. 多輪收斂與再次修訂鐵律

- **同條目多輪收斂**：若針對同一 `[REV-0N]` 主題進行多輪來回打磨，**直接原地更新該條目為最終摘要**，嚴禁將微調過程記成冗長流水帳。
- **後續再次修訂**：需追加新一輪修訂時，執行 `@{task}("agents-workflow.plan_add") aw.revision[@<topic>]` 自動生成下一個 `[REV-0N]` 節，勿覆寫已驗過之歷史修訂節（防觸發 `ANTI_TAMPER` 退回）。

## 3. 過站門禁與執行步驟

1. 原地完成目標異動，於對應 `### [REV-0N]` 節內完整填寫所有欄位（修訂類別、變更動機與範圍、異動檔案、變更摘要、驗證結果），**嚴禁留空欄位或殘留佔位符**。
2. 完成實測或靜態檢查驗證後，勾選該節核取方塊 `- [x]`，並執行 `@{task}("agents-workflow.plan_check")` 驗證合規並過站。

## 4. 極簡修訂完成卡（強制 End Turn）

```markdown
### [REV] aw.revision 修訂完成
- **產出文件**：`revision_log.md`、`plan.md`
- **修訂摘要**：[[REV-0N] 1~2 行變更內容與驗證結果]
- **異動清單**：[關鍵異動檔案路徑]
- **待確認事項**：`@{task}("agents-workflow.plan_check")` 已通過；請問是否繼續追加步階，或掛入 `aw.close` 宣告結案（歸檔須另經許可執行 `plan archive`）？
```
