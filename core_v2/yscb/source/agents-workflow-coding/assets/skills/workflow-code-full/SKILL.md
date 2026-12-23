---
name: workflow-code-full
description: 啟動標準軟體研發全流程工作流（需求規格、架構介面、實作、測試驗收與雙層文檔結案），落地於 plans/ 並受各階段門禁守護。觸發情境：新功能開發、跨模組重構、Public API 變更或中大型正式軟體架構演進時。
---

# 標準軟體研發全流程薄卡 (`code.full`)

本薄卡為 `code.full`（`code.p01`～`code.p06` → `[kdb.sync-docs]` → `code.p07`）之快速入口；容器決策遵循 @{skill}("plan")。

## 適用與前置紅線

- **適用**：新功能、Public API 異動、跨模組依賴或中大型重構（單步 `<= 100 LOC` 且零 API／零跨模組新依賴改走 `aw.revision`；巨型跨模組改拆 `aw.sub-plan`）。
- **需求未明先討論**：邊界仍模糊時先掛 `aw.discuss@init` 收斂 `DR-XX`，拍板後再原地追加 `code.full`。
- **品質與停靠底線**：實作與驗證遵循 `@{path}("standard://CodeQualityStandards.md")`、@{skill}("manual-ast")@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)、@{skill}("standards-testing")@{if.end}() 與 @{skill}("standards-docs")；`code.p06` 預設停靠 `[WAITING_APPROVAL]` 待開發者驗收簽核。

## 啟動與推進

1. 依 @{skill}("plan") 判定容器：`@{task}("agents-workflow.plan_new") <slug> -s code.full --model "<Model>"`（或原地 `plan add code.full`）。
2. **單步推進**：每步前精讀 `plan check` 回報之 `Guide:`（`code_p01`～`code_p07`）。
3. **顯式 @{skill}("auto") 連續推進**：開發者顯式指定 @{skill}("auto") 時，直接交由 @{skill}("auto") 與其 `code_auto_fastpath.md` 推進至 `code.p06`（無須重複翻閱各單階段手冊）。

## 常見踩坑指南 (Gotchas)

- **切勿在同一區間混放 `P{XX}-{YY}_auto.md` 與單階段 `P{NN}_*.md`**：將觸發 `[CONFLICT]` 退件。
- **切勿未過 `aw.close` 即宣告正式結案**：`code.p07` 過關後為 `IDLE` 態，確認無追加修訂後補掛 `aw.close` 方為 `CLOSED`。
