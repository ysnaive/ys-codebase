# Phase 04：實作步驟與文檔衝擊定稿契約 (`code.p04`)

本手冊定義 `code.p04` 階段之實作步驟規劃、雙層文檔衝擊盤點、左移需求追溯檢核與動刀前合規守門（Pre-Code Constitutional Analyze Gate）。

```markdown
code.p04 執行檢核表：
- [ ] 1. 依 P03 之 Bottom-Up DAG 撰寫 P04_implementation_plan.md 檔案異動與分步任務（TASK-XX）
- [ ] 2. 完成雙層文檔衝擊盤點（中觀 docs/ + 微觀 Public API Docstrings）
- [ ] 3. (逐項分檔模式) @{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)依 standards-testing 補齊 P06_test_plan.md §1 案例並驗證 100% 覆蓋完整追溯鏈@{if.else}()確認 P06_test_plan.md §1 建置／手測驗證清單完備@{if.end}()
- [ ] 4. 完成動刀前合規守門並勾選 §3 檢核項 [x]，執行 @{task}("agents-workflow.plan_check") 後呈遞狀態卡並 End Turn
```

## 1. 產物載體與雙層文檔衝擊盤點

- **載體**：逐項分檔寫 `P04_implementation_plan.md`（範本 `@{path}("aw.template://P04_implementation_plan.tmpl.md")`）；連續推進寫 `P{XX}-{YY}_auto.md` `§4`。
- **雙層文檔衝擊清冊（對齊 @{skill}("standards-docs")）**：
  - **中觀層 (`docs/`)**：評估是否更新模組手冊（`README.md`）、專題設計手冊或僅記錄反直覺工程妥協之 `DESIGN_NOTES.md`（不須更新則明填「免更」與理由）。
  - **微觀層 (Docstrings)**：列明所有新增／異動 Public API 須同步維護之 Docstrings 與關鍵不變量 Why-Driven 動機註解。

## 2. 左移追溯守門與檢核勾選 (`DR-XX -> FR/EC/NFR -> ADR -> TASK-XX -> FT/ET/RT`)

@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- **觸發 @{skill}("standards-testing")**：分檔模式定稿 `P06_test_plan.md` §1 前，確認測試檔符合「子系統 1:1 歸戶（`test_<subsystem>.*`）」並涵蓋正向副作用與負向異常攔截，確保完整軟體追溯鏈 **`DR-XX -> FR/EC/NFR -> ADR -> TASK-XX -> FT/ET/RT`** 零斷裂。
- **守門硬條件 (`gate_p04`)**：
  1. 分檔模式強制檢核 `P06_test_plan.md` 已存在（否則 `COMPANION` 退件），且涵蓋 `P01` 100% 活躍 `FR/EC/NFR` ID（遺漏任何 ID 即以 `TRACEABILITY` 退件）。
@{if.else}()- **守門硬條件 (`gate_p04`)**：
  1. 分檔模式強制檢核 `P06_test_plan.md` 驗證草案已存在（`testing: off` 豁免自動化追溯 ID 強制檢核）。
@{if.end}()
  2. `P04`（或合併檔 `§4`）內所有檢核方框皆須勾選 `- [x]`；未勾選時 `@{task}("agents-workflow.plan_check")` 停駐 `IN_PROGRESS`，嚴禁偷跑進 `code.p05` 改源碼。

## 3. 動刀前合規守門 (`Pre-Code Constitutional Analyze Gate`)

勾選 `§3` 檢核項前，強制核對三項硬指標（發現憲法級衝突立即修正規格或發起 @{skill}("discuss")）：
1. **`DR-XX` 與排除邊界零漏接／零偷渡**：前置決策 100% 落實於架構、API、任務與測試案例，未夾帶 `Explicitly Excluded` 範圍外功能。
2. **既有組件查重**：確認擬新增類別／函式未與既有工具重造輪子。
3. **工程品質紅線對照**：確認設計完全符合 `@{path}("aw.standard://CodeQualityStandards.md")` 與專案特化規範。

@{if.begin}(config="agents-workflow-coding:subagents", value="auto")
- **盲審委派**：凡屬全新功能／新建模組或跨模組／跨類別正交變更，優先依 `@{path}("aw.standard://BlindSubagentStandards.md")` 與 @{skill}("blind-subagent") 派發唯讀盲審子代理核查三項硬指標（無硬傷回傳 `REVIEW_STATUS: PASSED`）；局部單軸 Bug 修復由主代理內聯自檢。
@{if.elif}(config="agents-workflow-coding:subagents", value="manual")
- **內聯自檢**：預設由主代理完成結構化內聯自檢；高風險或跨模組設計可由開發者按需呼叫 @{skill}("blind-subagent")（標準契約見 `@{path}("aw.standard://BlindSubagentStandards.md")`）。
@{if.else}()
- **純內聯自檢**：於當前視窗完成結構化三項合規自檢並勾選確認後即可進入 `code.p05` 動刀實作。
@{if.end}()

@{slot}("CODE_P04_GUIDES")

## 4. Phase 04 結束 Checkpoint

實機跑過 `@{task}("agents-workflow.plan_check")` 後，對話僅呈遞極簡狀態卡並**立即 End Turn**：

```markdown
### 📐 code.p04 實作計畫與文檔衝擊已定稿
- **產出文件**：`plans/{plan_name}/P04_implementation_plan.md`、`P06_test_plan.md`（左移追溯已對齊；帳本：`plan.md`）
- **定稿摘要**：異動檔案 `[N]` 個 / 雙層文檔衝擊 `[N]` 項 / Pre-Code 合規守門通過
- **待確認事項**：請確認實作步驟與文檔規劃，是否授權進入 `code.p05`（任務實作）？
```
