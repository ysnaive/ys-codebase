# 特別授權高頻短循環開發契約 (`code.iterate-dev`)

本手冊定義 `code.iterate` 工作流中 `code.iterate-dev` 步階之特別授權邊界、強制工程底線、多輪 `[REV-01..NN]` 紀錄紀律與收尾驗收流轉協議。

```markdown
code.iterate-dev 執行檢核表：
- [ ] 1. 確認開發者已顯式授權啟動 code.iterate，依 iterate_revision_log.tmpl.md 建立 revision_log.md 並鎖定 §0 授權範圍
- [ ] 2. 每一短循環於 §1 追加 ### [REV-XX] 紀錄（異動檔案、變更摘要、實機驗證結果，零空欄位）並完成@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)實機測試回歸@{if.else}()建置／靜態檢查與手測留痕@{if.end}()
- [ ] 3. 迭代進行期間保持 §2 確認框未勾選 - [ ]（gate_iterate_dev 停駐 WAITING_APPROVAL），每輪結束精簡回報等待指示
- [ ] 4. 獲開發者確認迭代結束後勾選 §2 - [x]，執行 @{task}("agents-workflow.plan_check") 推進至 code.p06 → code.p07（含已織入之跨模組門禁）
```

## 1. 特別授權豁免與不可退讓底線

- **啟動前提（顯式授權鐵律）**：僅於開發者**明確要求／顯式授權**高頻短循環開發時使用 `code.iterate`；代理**嚴禁自行決定跳過 `code.full` 而主動套用 `code.iterate`**。
- **豁免項目**：
  1. 豁免 `code.p01`~`code.p05` 重型前置規格書撰寫。
  2. 豁免 `aw.revision` 之單步 `<= 100 LOC` 與公開 API 凍結上限，允許連續多輪快速調整介面與結構。
- **強制不可退讓底線**：
  1. **零臆測（Zero Speculation）**：每輪目標、破壞性邊界或架構取捨有歧義時立即提問，嚴禁擅自腦補。
  2. **零敷衍修補（Zero Shallow Patches）**：嚴守 `@{path}("aw.standard://CodeQualityStandards.md")`（禁靜默吞錯、禁放寬測試斷言、禁 1 行轉發殼、禁生產碼留存 `REV-XX` 工單註解）。
  3. **架構邊界與實機驗證**：遵循 @{skill}("manual-ast") 查核跨模組衝擊與第一方空間隔離（`source/`），@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)並遵循 @{skill}("standards-testing") 執行架構邊界測試與受影響子系統真實回歸（嚴禁未跑實測即宣告過關）@{if.else}()並執行建置／靜態檢查與手測留痕（`testing: off`）@{if.end}()。

## 2. 多輪 `[REV-01..NN]` 迭代紀錄與 `gate_iterate_dev` 守門

- **載體**：`revision_log.md`（範本 `@{path}("aw.template://iterate_revision_log.tmpl.md")`），帳本追蹤於 `plan.md`。
- **多輪追加規範**：每輪迭代於 `§1` 遞增建立 `### [REV-01]`、`### [REV-02]` … `### [REV-NN]`，逐項填寫非空條列欄位：
  - **異動檔案**：精確列出該輪修改之檔案路徑。
  - **變更摘要**：具體設計意圖與實質變更內容。
  - **實機驗證結果**：@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)實際執行之測試指令與通過計數@{if.else}()實際執行之建置／靜態檢查或手測摘要@{if.end}()。
- **守門硬檢核 (`gate_iterate_dev`)**：
  1. `§1` 必須至少含一節 `### [REV-XX]`，且每一條列欄位皆不可留空（否則觸發 `SECTION_STRUCTURE` 或 `EMPTY_FIELD` 退件）。
  2. `§2` 核取方框維持 `- [ ]` 時自動停駐 `IN_PROGRESS`（`WAITING_APPROVAL`），允許無限輪次持續追加 `[REV-XX]` 並增量驗證。
  3. 僅於開發者明確拍板「高頻迭代結束、進入驗收」後，始得勾選 `§2` `- [x]`（嚴禁擅自勾選）。

## 3. 銜接 `code.p06` → `code.p07` → `aw.close`

1. 勾選 `§2` `- [x]` 並執行 `@{task}("agents-workflow.plan_check")` 後，工作流推進至 `code.p06`。
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)2. **剛性短循環追溯鏈 (`REV-XX -> FT/ET/RT`)**：`gate_p06` 會自動抽取 `revision_log.md` 全部活躍 `REV-XX` 編號，強制要求 100% 映射至 `P06_test_plan.md` `§1` 之 `FT/ET/RT` 測試案例並補齊全量回歸與開發者 `§3` 簽核。
@{if.else}()2. **無自動化測試驗收（`testing: off`）**：`gate_p06` 豁免自動化 `REV-XX -> FT/ET/RT` 追溯，專責守門 `P06_test_plan.md` 建置／手測紀錄與開發者 `§3` 簽核。
@{if.end}()3. `code.p06` 過關後（若有織入跨模組門禁則先依下方指引過站），進入 `code.p07` 完成雙層文檔對齊（@{skill}("standards-docs")）；`code.p07` 過站後計畫進入 `IDLE` 態，待確認無追加修訂再過站 `aw.close` 結案（若開發者已明示最終結案則當輪接續 `aw.close` 封口）。

@{slot}("CODE_ITERATE_GUIDES")

## 4. 短循環階段回報卡（強制 End Turn）

```markdown
### ⚡ code.iterate-dev [REV-XX] 本輪迭代已完成
- **產出文件**：`plans/{plan_name}/revision_log.md`（帳本：`plan.md`；§2 維持待結束確認）
- **本輪摘要**：[異動檔案與變更摘要] / 實機回歸：`[通過計數]`
- **待確認事項**：請確認本輪成果，是否繼續下一輪 `[REV-NEXT]`，或授權勾選 §2 結束迭代並進入 `code.p06` 全量驗收？
```
