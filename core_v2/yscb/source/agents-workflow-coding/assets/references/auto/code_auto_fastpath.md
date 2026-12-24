# 軟體研發自動連續推進精實路徑 (Coding Lean Context Fast-Path)

本手冊供 @{skill}("auto") 於 `code.full`（含子計畫內執行 `code.full` 時）巡航時載入；通用啟動前提、四大熔斷與抵達狀態卡一律遵循 @{skill}("auto")，本手冊僅定義軟體研發獨有之合併載體、兩階段落檔與驗證守門。

## 1. 動態合併載體 (`P{XX}-{YY}_auto.md`) 與追溯鏈

- **合併區間與防腦裂 (`CONFLICT`)**：連續推進 `code.p01`~`code.p05` 相鄰階段時合併寫入單一 **`P{XX}-{YY}_auto.md`**（`01 <= XX < YY <= 05`，如 `P01-05_auto.md`）；已人工定案之前序分檔保留原名。同一階段嚴禁並存分檔 `P0N_*.md` 與覆蓋該階段之 `P{XX}-{YY}_auto.md`（否則 `plan check` 以 `[CONFLICT]` 退件）。
- **追溯鏈與獨立 P06**：合併檔與 `P06_test_plan.md` 鎖定 **`DR-XX -> FR/EC/NFR -> ADR -> TASK-XX -> FT/ET/RT`**（`code.iterate` 為 `REV-XX -> FT/ET/RT`）；`P06_test_plan.md` 始終獨立落檔並預設停靠 `WAITING_APPROVAL` 等待開發者簽核（僅獲 `aw.batch` 藍圖預授權或開發者明示免測時，勾選 `[跳過/免測]` 續推至 `code.p07`）。

## 2. 兩階段 JIT 讀模板與實作驗證紀律

```markdown
code.full（含子計畫內 code.full）精實巡航檢核表：
- [ ] 1. 座標定位：先以 @{if.begin}(has_skill="manual-kdb")@{skill}("manual-kdb")（`kdb search`）與 @{if.end}()@{skill}("manual-ast")（`ast outline` / `ast find`）鎖定真實異動檔案與符號簽名
- [ ] 2. 批次 A：僅讀 PXX-YY_auto.tmpl.md（先不讀 P06）→ 立即落檔 P{XX}-{YY}_auto.md（真實路徑、§2 顯式標定「測試策略歸類」與精確測試檔名、Signature-Only、§5 [ ]）並過動刀前合規自檢
- [ ] 3. 源碼實作：依 CodeQualityStandards.md 逐項完成 P01~P03 全部需求實作（核對無遺漏項目、無宣告卻未接線之死欄位／死重載）
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- [ ] 4. 補寫新測試與子系統回歸：讀取 @{skill}("standards-testing") → 依 §2 任務歸類先於既有或新建子系統測試檔補寫針對本次新行為／不變量／邊界的新測試方法（禁止僅跑既有回歸替代補測）→ 執行受影響子系統全量回歸全綠
@{if.else}()- [ ] 4. 建置與靜態驗證（testing=off）：執行專案建置／型別或靜態檢查並確認 0 錯誤，整理人工手測項目
@{if.end}()- [ ] 5. 批次 B：驗證完成後再讀 P06_test_plan.tmpl.md → 更新合併檔勾選 [x]（偏差已回寫）→ 寫出 P06_test_plan.md → 跑單次 `@{task}("agents-workflow.plan_check", detail="usage")`（帶 `--auto` 與 `--model`）與 Pre-UX 審查 → 輸出卡片 End Turn
```

1. **先定位座標、再批次 A 落檔（先不預讀 `P06`）**：
   - 先用 @{skill}("manual-ast") 鎖定真實檔案路徑與既有簽名，避免在規格檔留下 `src/...` 或 `tests/.../*` 佔位路徑；座標鎖定後**僅讀取** `@{path}("template://PXX-YY_auto.tmpl.md")`，**讀完模板即刻寫出 `P{XX}-{YY}_auto.md`**（於 `§2` 顯式完成「測試策略歸類」並寫明具體測試檔路徑），免逐份讀 `code_p01..05.md`。
   - **DRY 與 `§3` Signature-Only**：異動清單單點列於 `§2`；`§3` 僅寫型別簽名與例外契約（不預貼函式本體）；動刀前核對 `DR-XX`、排除邊界與 `@{path}("standard://CodeQualityStandards.md")`@{if.begin}(config="agents-workflow-coding:subagents", value="auto")（全新功能／新建模組或跨模組正交變更優先依 `@{path}("standard://BlindSubagentStandards.md")` 派發唯讀盲審子代理；局部單軸修復內聯自檢）@{if.else}()（內聯結構化自檢）@{if.end}()。
2. **源碼實作與驗證階段**：
   - 嚴禁以死代碼、宣告未接線欄位、預設初始化消音警告或降低公開 API 可見性敷衍過關@{if.begin}(config="agents-workflow-coding:subagents", value="auto")（跨模組正交實作可依 `@{path}("standard://SubagentStandards.md")` 拆派實作子代理）@{if.end}()。
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)   - **補測先行，回歸收底**：動 `tests/` 或跑任何測試前**必先讀取 @{skill}("standards-testing")**，依 `P02` 測試策略歸類先補齊針對本次改動的新單元／邊界／防退化測試方法，再執行**對應子系統全量回歸**（不以既有回歸替代補測，也不以單一窄濾鏡代替回歸）。
@{if.else}()   - **無自動化測試模式（`testing: off`）**：完成建置／靜態檢查確保 0 錯誤，並將關鍵行為與邊界整理為 `P06` 手測核對項目。
@{if.end}()   - **同對話跨子計畫模板免重讀**：同 Session 連續推進多個 `sub_XX` 且未發生 Context Compaction 時，可直接沿用已載入之 `PXX-YY_auto.tmpl.md` 與 `P06_test_plan.tmpl.md` 結構。
3. **批次 B（收尾與單次檢核）**：
   - 確認全部需求項目@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)與新增測試@{if.end}()皆真實落地後，讀取 `@{path}("template://P06_test_plan.tmpl.md")`，將合併檔 `§4`/`§5` 勾選 `[x]`（若有 `Major`/`Critical` 偏差必回寫並標註 **`已回寫`**），一次寫出 `P06_test_plan.md`（預設 `§3` 留 `- [ ] Pending`；唯有獲 `aw.batch` 藍圖預授權之中繼子計畫或開發者明示免測之計畫，始可勾選 `- [x]` 標註 `[跳過/免測]` 並續推 `code.p07`）。
   - 執行單次 `@{task}("agents-workflow.plan_check", detail="usage")`（帶 `--auto` 與 `--model`）並完成 Pre-UX 靜態審查（零死代碼、零未接線功能、零 Public API 破壞、零工單註解）；單案停靠 `[WAITING_APPROVAL]` 時依 @{skill}("auto") §5 卡片回報並 End Turn。
