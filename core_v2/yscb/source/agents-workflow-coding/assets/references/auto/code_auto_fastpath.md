# 軟體研發自動連續推進精實路徑 (Coding Lean Context Fast-Path)

本手冊定義 @{skill}("auto") 於 `code.full` 或母傘 `aw.sub-plan`（`sub_XX`）巡航推進時之精實上下文路徑、動態合併載體命名規則、兩階段 JIT 讀模板紀律、完整追溯鏈鎖定與 `code.p06` 驗收停靠協議。

## 1. 啟動前提與三大熔斷防線

- **適用前提**：僅適用於前置討論（`aw.discuss`）已定案或處於 `code.p01`~`code.p05` 之 `code.full`／`aw.sub-plan` 計畫；嚴禁於未確認需求或 `aw.revision` 下觸發。
- **三大熔斷防線**：
  1. **零臆測熔斷**：遇規格或邊界歧義立即停手提問，嚴禁腦補。
  2. **偏差／失敗熔斷**：實作遭遇 `Major`/`Critical` 偏差或同一錯誤連續 2 次修復失敗時，立即中斷並觸發 @{skill}("discuss")。
  3. **`code.p06` 人工／UX 驗收絕對停靠**：無論單一 `code.full` 或母傘 `aw.sub-plan` 巡航，每抵達 `code.p06`（`WAITING_APPROVAL`）皆強制停步等待開發者簽核，僅於開發者明確預授權 `[跳過/免測]` 時始可依授權勾選 `§3` 並續推後續結案步階。

## 2. 動態合併載體 (`P{XX}-{YY}_auto.md`) 與完整追溯鏈鎖定

- **動態合併區間**：凡連續自動產出 `code.p01`~`code.p05` 相鄰階段，合併寫入單一 **`P{XX}-{YY}_auto.md`**（須滿足 `01 <= XX < YY <= 05`，例：`P01-05_auto.md`、`P01-04_auto.md`、`P03-05_auto.md`）；已由人工單獨定案之前序分檔保留原名。
- **防腦裂守門 (`CONFLICT`)**：同一階段嚴禁同時存在分檔 `P0N_*.md` 與覆蓋該階段之 `P{XX}-{YY}_auto.md`，否則 `@{task}("agents-workflow.plan_check")` 直接以 `[CONFLICT]` 退件。
- **完整軟體追溯鏈鐵律**：合併檔與 `P06_test_plan.md` 仍須 100% 鎖定 **`DR-XX -> FR/EC/NFR -> ADR -> T-XX -> FT/ET/RT`**（若為 `code.iterate` 則為 **`REV-XX -> FT/ET/RT`**），且 `P06_test_plan.md` 始終獨立落檔。

## 3. 兩階段 JIT 讀模板與精實推進行動

```markdown
code.full / aw.sub-plan 自動巡航檢核表：
- [ ] 批次 A：讀 PXX-YY_auto.tmpl.md → 立即落檔 P{XX}-{YY}_auto.md（§1~§4 規格 + §5 待辦 [ ]），動刀前過 Pre-Code 合規守門
- [ ] 實作期：依 CodeQualityStandards.md 完成源碼與 Docstrings
- [ ] 測試期（強制先讀）：修改 `tests/` 或執行任何測試指令前，**強制先讀取 @{skill}("standards-testing")** 載入專案測試宿主與標準回歸指令（嚴禁猜測測試指令或對非測試專案空跑 0 測試）
- [ ] 批次 B：讀 P06_test_plan.tmpl.md → 更新合併檔勾選 [x]（含偏差已回寫）→ 一次寫出 P06_test_plan.md → 跑單次 `@{task}("agents-workflow.plan_check", detail="usage")` 與 Pre-UX 審查 → 呈遞卡片並 End Turn
```

1. **批次 A（兩階段 JIT 讀模板與動刀前 `Pre-Code Constitutional Analyze Gate`）**：
   - 即時讀取 `@{path}("template://PXX-YY_auto.tmpl.md")`，**讀完必須立即寫出 `P{XX}-{YY}_auto.md`（中間嚴禁穿插源碼讀取工具呼叫，防止 Context 失憶漏章節）**；免預建空白 `P06` 且免逐份讀取 `code_p01..05.md`。
   - **DRY 與 `§3` Signature-Only 鐵律**：異動檔案清單單點定義於 `§2`；`§3` 僅寫類別／函式簽名與例外契約（**嚴禁預貼實作碼本體**）；任務清單與勾選合一於 `§5`。
   - 動刀前核對 `DR-XX` 與排除邊界零漏接、既有組件零重造輪子與 `@{path}("standard://CodeQualityStandards.md")` 紅線@{if.begin}(config="agents-workflow-coding:subagents", value="auto")（全新功能／新建模組或跨模組正交變更優先依 `@{path}("standard://BlindSubagentStandards.md")` 與 `@{path}("skill://plan/references/exploration-and-delegation.md")` 派發唯讀盲審子代理；局部單軸修復由主代理內聯自檢）@{if.else}()（於當前視窗完成結構化內聯自檢）@{if.end}()。
2. **實作期、測試前強制載入與同對話模板快取復用**：
   - 遵循 `@{path}("standard://CodeQualityStandards.md")` 完成源碼實作；**凡準備修改 `tests/` 或執行任何測試指令前，強制先讀取 @{skill}("standards-testing")**（載入專案特化測試宿主、回歸指令與排除項目），嚴禁猜測指令或對非測試專案空跑 0 測試即宣告通過，並確實執行**新增單元／邊界測試 + 對應子系統全量回歸 + 專案架構邊界測試**（嚴禁僅跑單一窄濾鏡單測即宣告回歸通過）@{if.begin}(config="agents-workflow-coding:subagents", value="auto")（全新功能或跨模組／跨類別正交實作可依 `@{path}("standard://SubagentStandards.md")` 拆派知情實作子代理）@{if.end}()。
   - **同對話跨子計畫模板免重讀豁免 (`Same-Session Template Cache Reuse`)**：同 Session 連續推進多個母傘 `sub_XX` 且未發生 Context Compaction 時，後續子計畫可沿用已載入之 `PXX-YY_auto.tmpl.md` 與 `P06_test_plan.tmpl.md` 結構，免重複讀檔。
3. **批次 B（收尾與單次檢核）**：
   - 即時讀取 `@{path}("template://P06_test_plan.tmpl.md")`，將合併檔 `§4`/`§5` 全部勾選 `[x]`（若有 `Major`/`Critical` 偏差須回寫前置章節並明標 **`已回寫`**），並一次寫出 `P06_test_plan.md`（`§1` 100% 映射 `P01` ID、`§2` 填實測 `Passed`、`§3` 單案留 `- [ ] Pending`；僅母傘批次預授權免測時勾選 `[跳過/免測]` 依序推進後續結案步階）。
   - 執行單次 `@{task}("agents-workflow.plan_check", detail="usage")`（帶入 `--model`）並完成支柱三 Pre-UX 靜態審查（零敷衍修補、零碎片測試、零工單註解）。

## 4. 抵達 P06 驗收停靠卡（強制 End Turn）

```markdown
### 🚦 軟體研發自動連續推進已抵達 code.p06 驗證 Checkpoint
- **產出文件**：`plans/{plan_name}/P{XX}-{YY}_auto.md`、`P06_test_plan.md`（§3 待簽核；帳本：`plan.md`）
- **推進摘要**：`code.p{XX}~p05` 合併落檔完成；子系統回歸 100% Passed、`@{task}("agents-workflow.plan_check")` 與 Pre-UX 審查通過
- **手動／UX 驗收項目**：[條列操作步驟與預期；無則填「無」]
- **待確認事項**：請確認驗收結果為 `[測試通過]` 或 `[跳過/免測]`，確認後將依 `plan.md` 推進至後續步階（至 `code.p07` 與 `aw.close` 結案）。
```
