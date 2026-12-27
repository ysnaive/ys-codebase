# 軟體研發自動連續推進精實路徑 (Coding Lean Context Fast-Path)

本手冊供 @{skill}("auto") 於 `code.full`（含子計畫內執行 `code.full` 時）巡航時載入；通用啟動前提、四大熔斷與抵達狀態卡一律遵循 @{skill}("auto")，本手冊僅定義軟體研發獨有之合併載體、兩階段落檔與驗證守門。

## 1. 動態合併載體 (`P{XX}-{YY}_auto.md`) 與追溯鏈

- **合併區間與防腦裂 (`CONFLICT`)**：連續推進 `code.p01`~`code.p05` 相鄰階段時合併寫入單一 **`P{XX}-{YY}_auto.md`**（`01 <= XX < YY <= 05`，如 `P01-05_auto.md`）；已人工定案之前序分檔保留原名。同一階段嚴禁並存分檔 `P0N_*.md` 與覆蓋該階段之 `P{XX}-{YY}_auto.md`（否則 `plan check` 以 `[CONFLICT]` 退件）。
- **追溯鏈與獨立 P06**：合併檔與 `P06_test_plan.md` 鎖定 **`DR-XX -> FR/EC/NFR -> ADR -> TASK-XX -> FT/ET/RT`**（`code.iterate` 為 `REV-XX -> FT/ET/RT`）；`P06_test_plan.md` 始終獨立落檔並預設停靠 `WAITING_APPROVAL` 等待開發者簽核（僅獲 `aw.batch` 藍圖預授權或開發者明示免測時，勾選 `[跳過/免測]` 續推至 `code.p07`）。

## 2. 兩階段 JIT 讀模板與實作驗證紀律

```markdown
code.full（含子計畫內 code.full）精實巡航檢核表：
- [ ] 1. 全子系統探索與核心取證：先以 @{skill}("manual-ast")（`ast grep` 批次多字面值＋`ast find`＋`ast outline`）@{if.begin}(has_skill="manual-kdb")及 @{skill}("manual-kdb")（查閱詞典與受影響目錄託管文檔清單）@{if.end}()鎖定全部異動檔與非呼叫引用，並**在落檔規格前並發取證核心實作與 1–2 份對應測試慣例**（`<=150L` 小檔一次直讀；`>150L` 大檔先 `ast outline`，**唯讀參考檔／介面／既有測試**一律用單次多目標 `ast slice` 或 `<=120L` 窄讀、嚴禁數百行大段直讀；**已確認欲修改之目標成員**依 `outline` `Lstart-Lend` 同輪一次讀完該成員，禁跨多輪每次 50 行擠牙膏）
- [ ] 2. 批次 A：僅讀 PXX-YY_auto.tmpl.md（先不讀 P06 與長篇標準檔）→ 立即落檔 P{XX}-{YY}_auto.md（真實路徑、§2 顯式標定「測試策略歸類」與精確測試檔名、Signature-Only、§5 [ ]）並過動刀前合規自檢
- [ ] 3. 源碼實作：依 P01~P03 逐項完成全部需求實作（嚴守紅線：無死代碼／未接線欄位／吞例外／降低 API 可見性，生產註解禁殘留工單編號）
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- [ ] 4. 補寫新測試與子系統回歸：讀取 @{skill}("standards-testing") → 依 §2 歸類先核對既有代表測試檔慣例，優先於既有子系統測試檔擴充邊界與負向案例（僅全新獨立子系統新建檔，禁僅跑舊回歸替代補測）→ 執行受影響子系統全量回歸全綠
@{if.else}()- [ ] 4. 建置與靜態驗證（testing=off）：執行專案建置／型別或靜態檢查並確認 0 錯誤，整理人工手測項目
@{if.end}()- [ ] 5. 批次 B：驗證完成後先過 Pre-UX 靜態審查，再讀 P06_test_plan.tmpl.md → 更新合併檔勾選 [x]（偏差已回寫）→ 寫出 P06_test_plan.md → 跑單次 `@{task}("agents-workflow.plan_check", detail="usage")`（帶 `--auto` 與 `--model`）→ 輸出卡片 End Turn
```

1. **先讀透核心實作與既有測試慣例、再批次 A 落檔（先不預讀 `P06`）**：
   - 先完成全部目標子系統之核心邏輯與非呼叫引用取證（避免只拿到檔名就倉促寫規格、動工後被迫反覆串行微查）；取證完成後**僅讀取** `@{path}("aw.template://PXX-YY_auto.tmpl.md")`，**讀完即寫出 `P{XX}-{YY}_auto.md`**（於 `§2` 顯式完成「測試策略歸類」與精確測試檔路徑），免逐份讀 `code_p01..05.md`。
   - **DRY 與 `§3` Signature-Only**：異動清單單點列於 `§2`；`§3` 僅寫型別簽名與例外契約（不預貼函式本體）；動刀前內聯核對 `DR-XX`、排除邊界與品質紅線（零死代碼、零未接線欄位、零吞例外、零工單註解；免於早階預讀 `CodeQualityStandards.md`）@{if.begin}(config="agents-workflow-coding:subagents", value="auto")（全新功能／新建模組或跨模組正交變更優先依 `@{path}("aw.standard://BlindSubagentStandards.md")` 派發唯讀盲審子代理；局部單軸修復內聯自檢）@{if.else}()（內聯結構化自檢）@{if.end}()。
2. **源碼實作與驗證階段**：
   - 嚴禁以死代碼、宣告未接線欄位、預設初始化消音警告或降低公開 API 可見性敷衍過關@{if.begin}(config="agents-workflow-coding:subagents", value="auto")（跨模組正交實作可依 `@{path}("aw.standard://SubagentStandards.md")` 拆派實作子代理）@{if.end}()。
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)   - **補測先行，回歸收底**：動 `tests/` 或跑任何測試前**必先讀取 @{skill}("standards-testing")**，依 `P02` 測試策略歸類先補齊針對本次改動的新單元／邊界／防退化測試方法，再執行**對應子系統全量回歸**（不以既有回歸替代補測，也不以單一窄濾鏡代替回歸）。
@{if.else}()   - **無自動化測試模式（`testing: off`）**：完成建置／靜態檢查確保 0 錯誤，並將關鍵行為與邊界整理為 `P06` 手測核對項目。
@{if.end}()   - **同對話跨子計畫模板免重讀**：同 Session 連續推進多個 `sub_XX` 且未發生 Context Compaction 時，可直接沿用已載入之 `PXX-YY_auto.tmpl.md`、`P06_test_plan.tmpl.md` 與 `P07_walkthrough.tmpl.md` 結構；**若剛發生 Context Compaction 或本輪尚未讀取對應 `.tmpl.md`，撰寫 `P06`/`P07` 前必先讀一次範本對齊精確 H2 標題**（防 `SECTION_STRUCTURE` 退件）。
3. **批次 B（Pre-UX 審查、收尾落檔與單次檢核）**：
   - 先完成 Pre-UX 靜態審查（核查零死代碼、零未接線功能、零 Public API 破壞與零工單註解）@{if.begin}(config="agents-workflow-coding:subagents", value="auto")（全新功能／新建模組或跨模組正交變更優先依 `@{path}("aw.standard://BlindSubagentStandards.md")` 派發唯讀盲審子代理；局部單軸修復內聯自檢）@{if.else}()（內聯對照 `git status --short` 與 `git diff HEAD` 自檢）@{if.end}()；確認全部需求項目@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)與新增測試@{if.end}()皆真實落地後，讀取 `@{path}("aw.template://P06_test_plan.tmpl.md")`，將合併檔 `§4`/`§5` 勾選 `[x]`（若有 `Major`/`Critical` 偏差必回寫並標註 **`已回寫`**），一次寫出 `P06_test_plan.md`（預設 `§3` 留 `- [ ] 待驗收`、勿留 `[Pending]`；唯有獲 `aw.batch` 藍圖預授權之中繼子計畫或開發者明示免測之計畫，始可勾選 `- [x]` 標註 `[跳過/免測]` 並確保 `§3` 無殘留未勾 `- [ ]` 核取框，續推 `code.p07`）。
   - 隨後執行單次 `@{task}("agents-workflow.plan_check", detail="usage")`（帶 `--auto` 與 `--model`）；單案停靠 `[WAITING_APPROVAL]` 時依 @{skill}("auto") §5 卡片回報並 End Turn。
