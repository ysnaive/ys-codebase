@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)---
name: workflow-code-perf-loop
description: 啟動不變性效能優化閉環工作流（前置自檢、自治多輪效能實驗與總驗收審計），於 plans/ 留存契約與實驗日誌。觸發情境：在外部語意、Public API 與測試不變前提下進行可量化效能優化時。
---

# 不變性效能優化閉環薄卡 (`code.perf-loop`)

本薄卡為 `code.perf-loop`（`code.perf-preflight` → `code.perf-run` → `code.perf-review`）之快速入口；計畫容器決策與 `plan.md` 帳本規則一律遵循 @{skill}("plan")。

## 適用時機

- **適用**：在**外部業務行為不變**、**Public API 簽名與語意不變**、**既有測試與 `tests/` 唯讀不變**三不變前提下，執行證據驅動之多輪可量化效能優化。
- **排除**：需調整業務語意、破壞性重構公開介面或放寬測試斷言之優化，改走 `code.full`。

## 核心紅線與前置條件

1. **三項專案前置自檢硬門禁**：啟動實驗前必實機取證 ① 測試防護網 100% 通過、② 低雜訊可重現剖析／量測流程、③ 乾淨 Git 工作樹與獨立實驗分支，寫入 `perf_charter.md` 並鎖定至少一項停止條件與 KEEP 門檻，獲開發者勾選 `[授權啟動]` 後始可進入 `code.perf-run`。
2. **雙出口不變性紀律**：內部無損加速走 **Exit A**（`experiment_log.md` 逐輪記假設、數據、`KEEP`/`REVERT`）；凡觸及行為、API 或 `tests/` 之點子走 **Exit B**（零改碼登記至 `deferred_audit.md`）。
3. **終檢回歸簽核**：實驗達停止條件後進入 `code.perf-review`，於 `perf_summary.md` 檢附全量回歸、`tests/` 零異動證據與 Exit B 處置清單，等待開發者 `[驗收通過]`。

## 啟動與推進方式

1. 依 @{skill}("plan") 判定容器後啟動：
   - 新建計畫：`@{task}("agents-workflow.plan_new") <slug> -s code.perf-loop --model "<Model>"`
   - 既有計畫原地銜接：`@{task}("agents-workflow.plan_add") code.perf-loop --model "<Model>"`
2. 依前沿精讀 `Guide:`（`@{path}("skill://plan/references/code_perf_preflight.md")` → `code_perf_run.md` → `code_perf_review.md`），並以 `@{task}("agents-workflow.plan_check")` 驗證推進。

## 常見踩坑指南 (Gotchas)

- **切勿在三項前置自檢未全數通過時強行啟動實驗**：`gate_perf_preflight` 會強制退件（`PREFLIGHT_READINESS`），且禁止在無回歸保護下自治改碼。
- **切勿為了讓效能實驗過關而修改 `tests/`**：`code.perf-loop` 期間 `tests/` 為絕對唯讀紅線，涉及契約變動一律轉記 `deferred_audit.md`。
@{if.end}()
