# 軟體研發自動連續推進精實路徑 (Coding Lean Context Fast-Path)

本手冊供 @{skill}("auto") 於 `code.full` 或母傘 `aw.sub-plan`（`sub_XX`）巡航時載入；通用啟動前提、四大熔斷與抵達狀態卡一律遵循 @{skill}("auto")，本手冊僅定義軟體研發獨有之合併載體、兩階段落檔與測試守門。

## 1. 動態合併載體 (`P{XX}-{YY}_auto.md`) 與追溯鏈

- **合併區間與防腦裂 (`CONFLICT`)**：連續推進 `code.p01`~`code.p05` 相鄰階段時合併寫入單一 **`P{XX}-{YY}_auto.md`**（`01 <= XX < YY <= 05`，如 `P01-05_auto.md`）；已人工定案之前序分檔保留原名。同一階段嚴禁並存分檔 `P0N_*.md` 與覆蓋該階段之 `P{XX}-{YY}_auto.md`（否則 `plan check` 以 `[CONFLICT]` 退件）。
- **追溯鏈與獨立 P06**：合併檔與 `P06_test_plan.md` 鎖定 **`DR-XX -> FR/EC/NFR -> ADR -> T-XX -> FT/ET/RT`**（`code.iterate` 為 `REV-XX -> FT/ET/RT`）；`P06_test_plan.md` 始終獨立落檔並預設停靠 `WAITING_APPROVAL` 等待開發者簽核（僅預授權免測時勾選 `[跳過/免測]` 續推至 `code.p07`）。

## 2. 兩階段 JIT 讀模板與實作測試紀律

```markdown
code.full / aw.sub-plan 精實巡航檢核表：
- [ ] 1. 座標定位：先以 @{skill}("manual-ast")（kdb search / ast outline）鎖定真實異動檔案與符號簽名
- [ ] 2. 批次 A：讀 PXX-YY_auto.tmpl.md → 立即落檔 P{XX}-{YY}_auto.md（真實路徑、Signature-Only、§5 [ ]）並過動刀前合規自檢
- [ ] 3. 實作與測試期（強制先讀）：依 CodeQualityStandards.md 實作；動 `tests/` 或跑測前先讀 @{skill}("standards-testing")，補齊新單元／邊界測試並跑通子系統全量回歸（嚴禁空跑 0 測試充數）
- [ ] 4. 批次 B：讀 P06_test_plan.tmpl.md → 更新合併檔勾選 [x]（偏差已回寫）→ 寫出 P06_test_plan.md → 跑單次 `@{task}("agents-workflow.plan_check", detail="usage")` 與 Pre-UX 審查 → 輸出卡片 End Turn
```

1. **先定位座標、再批次 A 落檔**：
   - 先用 @{skill}("manual-ast") 鎖定真實檔案路徑與既有簽名，避免在規格檔留下 `src/...` 佔位路徑；座標鎖定後再讀取 `@{path}("template://PXX-YY_auto.tmpl.md")`，**讀完模板即刻寫出 `P{XX}-{YY}_auto.md`**（防寫檔中途發生 Context 壓縮遺忘模板結構），免逐份讀 `code_p01..05.md`。
   - **DRY 與 `§3` Signature-Only**：異動清單單點列於 `§2`；`§3` 僅寫型別簽名與例外契約（不預貼函式本體）；動刀前核對 `DR-XX`、排除邊界與 `@{path}("standard://CodeQualityStandards.md")`@{if.begin}(config="agents-workflow-coding:subagents", value="auto")（全新功能／新建模組或跨模組正交變更優先依 `@{path}("standard://BlindSubagentStandards.md")` 派發唯讀盲審子代理；局部單軸修復內聯自檢）@{if.else}()（內聯結構化自檢）@{if.end}()。
2. **實作、補測與同 Session 模板快取復用**：
   - 嚴禁以死代碼、預設初始化消音警告或降低公開 API 可見性敷衍過關；修改 `tests/` 或跑任何測試前**必先讀取 @{skill}("standards-testing")**，補齊需求要求之新增單元／邊界測試並執行**對應子系統全量回歸**（不以單一窄濾鏡代替回歸）@{if.begin}(config="agents-workflow-coding:subagents", value="auto")（跨模組正交實作可依 `@{path}("standard://SubagentStandards.md")` 拆派實作子代理）@{if.end}()。
   - **同對話跨子計畫模板免重讀**：同 Session 連續推進多個 `sub_XX` 且未發生 Context Compaction 時，可直接沿用已載入之 `PXX-YY_auto.tmpl.md` 與 `P06_test_plan.tmpl.md` 結構。
3. **批次 B（收尾與單次檢核）**：
   - 讀取 `@{path}("template://P06_test_plan.tmpl.md")`，先確認所有需求項目與新測試均真實落地，再將合併檔 `§4`/`§5` 勾選 `[x]`（若有 `Major`/`Critical` 偏差必回寫並標註 **`已回寫`**），一次寫出 `P06_test_plan.md`（`§1` 全映射 `P01` ID、`§2` 填實測結果、`§3` 單案留 `- [ ] Pending`）。
   - 執行單次 `@{task}("agents-workflow.plan_check", detail="usage")`（帶 `--model`）並完成 Pre-UX 靜態審查（零死代碼、零未接線功能、零 Public API 破壞、零工單註解），依 @{skill}("auto") §5 卡片回報並 End Turn。
