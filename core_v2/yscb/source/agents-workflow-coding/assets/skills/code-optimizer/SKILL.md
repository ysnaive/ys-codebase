---
name: code-optimizer
description: 針對存量業務源碼執行五維度診斷（D1~D5）與行為無損重構（S1~S6）。僅於顯式觸發時執行，嚴禁主動觸發。
---

# 存量代碼診斷與無損重構器 (Code Optimizer)

本技能遵循 `@{path}("standard://CodeQualityStandards.md")` 對既有業務代碼執行結構純化：

## 1. 前置三維度定錨

與開發者確認：① 包含式目標範圍（單檔 / 單模組 / 全專案）、② 生命週期階段（收斂期 vs. 維護期）@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)、③ 審計與實作軌道（主代理內聯或委派唯讀盲審子代理）@{if.end}()。

## 2. 立項實證調研與無損手術

1. 立項啟動 `code.research@code_optimization_audit` 產出 `R01_code_optimization_audit.md`，依 `D1~D5` 診斷並對疑似死代碼執行 `callers` 與全文雙重查證。
2. 停駐於 `aw.r05_conclude` 呈遞三出口裁決卡；經開發者拍板出口 ① 後，按影響尺度執行 `yscb aw plan add aw.revision` 或 `yscb aw plan add code.full`。
3. 依 `S1~S6` 完成行為無損重構並通過全量回歸測試與 Before/After 指標對照。

@{slot}("CODE_OPTIMIZER_STANDARDS")
