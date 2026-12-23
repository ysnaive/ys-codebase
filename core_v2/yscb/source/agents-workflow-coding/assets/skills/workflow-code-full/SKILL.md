---
name: workflow-code-full
description: 啟動標準軟體研發全流程工作流（code.full：P01 需求規格至 P07 完工結案，含 kdb.sync-docs 織入），落地於 plans/ 並受各階段門禁守護。觸發情境：新功能開發、跨模組重構、Public API 變更或中大型正式軟體架構演進時。
---

# 標準軟體研發全流程薄卡 (`code.full`)

本薄卡為 `code.full`（`code.p01` → `code.p02` → `code.p03` → `code.p04` → `code.p05` → `code.p06` → `[kdb.sync-docs]` → `code.p07`）之快速入口；計畫容器決策與 `plan.md` 帳本規則一律遵循 @{skill}("plan")。

## 適用時機

- **適用**：新功能研發、Public API 新增／修改、跨模組依賴變更、或中大型結構重構與架構演進。
- **改選其他軌道**：單步可控 `<= 100 LOC` 且零 API／零跨模組新依賴改走 `aw.revision`；大型跨模組專題可拆分母傘 `aw.sub-plan@<slug>`。

## 核心紅線與前置條件

1. **需求未明先對齊**：若需求仍有模糊邊界，先掛起手 `aw.discuss@init` 收斂 `DR-XX`，拍板後再原地追加 `code.full`，嚴禁預掛未拍板交付流。
2. **品質、測試與雙層文檔底線**：實作與驗收嚴守 `@{path}("standard://CodeQualityStandards.md")`、@{skill}("manual-ast")、@{skill}("standards-testing") 與 @{skill}("standards-docs")（`docs/` + Docstrings）。
3. **P06 人工簽核卡點**：`code.p06` 預設停靠 `[WAITING_APPROVAL]` 等開發者實機驗收簽核（`[測試通過]` 或 `[跳過/免測]`），不可擅自勾選。

## 啟動與推進方式

1. 依 @{skill}("plan") 判定容器後啟動：
   - 新建計畫：`@{task}("agents-workflow.plan_new") <slug> -s code.full --model "<Model>"`
   - 既有計畫原地銜接：`@{task}("agents-workflow.plan_add") code.full --model "<Model>"`
2. 進入每步前精讀 `@{task}("agents-workflow.plan_check")` 回報之 `Guide:`（`code_p01`～`code_p07`）；欲連續推進 `P01`~`P05` 合併為 `P{XX}-{YY}_auto.md`，僅於開發者顯式呼叫 @{skill}("auto") 時啟用。

## 常見踩坑指南 (Gotchas)

- **切勿在同一區間混放 `P{XX}-{YY}_auto.md` 與對應單階段 `P{NN}_*.md`**：將觸發 `[CONFLICT]` 防腦裂門禁退件。
- **切勿未過 `aw.close` 即宣告正式結案**：`code.p07` 過關後計畫處於 `IDLE` 態，待確認無追加微調再執行 `@{task}("agents-workflow.plan_add") aw.close`。
