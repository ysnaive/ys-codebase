---
name: auto
description: 針對需求與決策已確認之計畫自動連續推進多個工作流步階。僅於顯式觸發時啟動，嚴禁未授權主動連續推進。
---

# 自動連續推進引擎 (Auto Continuous Execution)

## 1. 啟動前提

- 僅於開發者顯式要求連續推進，且核心決策（`aw.discuss`）已確認時啟用。
- 推進過程須於每個關鍵檢核點執行 `yscb aw plan check` 驗證合規，遇 `FAIL` 或超出授權邊界立即熔斷停手並觸發 @{skill}("discuss")。

## 2. 領域連續推進規則

@{slot}("AUTO_DOMAIN_RULES")
