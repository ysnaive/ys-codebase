---
name: test-optimizer
description: 針對存量 tests/ 目錄執行六大病灶體檢（T-01~T-06）與子系統 1:1 歸戶純化。僅於顯式觸發時執行，嚴禁主動觸發。
---

# 測試集六維度體檢與歸戶純化器 (Test Optimizer)

本技能對照 @{skill}("testing-sop") 六大鐵律對既有測試集執行專項純化：

## 1. 範圍與軌道定錨

與開發者確認目標測試目錄@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)及審查軌道（主代理內聯或派發唯讀盲審子代理掃描）@{if.end}()。

## 2. 立項掃描與 1:1 歸戶重構

1. 啟動 `code.research@test_suite_purification_audit` 產出 `R01_test_suite_purification_audit.md`，盤點六大病灶（`T-01` 空殼斷言、`T-02` 計畫名碎片檔、`T-03` 歷史墓碑、`T-04` 跨層反向耦合、`T-05` 狀態污染、`T-06` 負向漏測）並提出「既有測試檔 → `test_<subsystem>.*`」映射表。
2. 停駐於 `aw.r05_conclude` 待開發者核定歸戶與刪除清單後，原地升級執行歸併重構與零殘留全綠回歸。

@{slot}("TEST_OPTIMIZER_STANDARDS")
