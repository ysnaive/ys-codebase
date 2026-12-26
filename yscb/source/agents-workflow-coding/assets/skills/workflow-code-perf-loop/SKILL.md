@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)---
name: workflow-code-perf-loop
description: 啟動不變性效能優化閉環工作流（前置策略自檢、單點或多波次 Wave 實驗反詰、與總驗收審計），於 plans/ 留存契約與實驗日誌。觸發情境：在外部語意與 Public API 不變前提下進行可量化效能優化、剖析埋點完善或全倉多軸體檢時。
---

# 不變性效能優化閉環薄卡 (`code.perf-loop`)

本薄卡為 `code.perf-loop`（`code.perf-preflight` → `code.perf-run` → `code.perf-review`）之快速入口；計畫容器決策與 `plan.md` 帳本規則一律遵循 @{skill}("plan")。

## 適用時機

- **適用**：在**外部業務行為不變**、**Public API 簽名與語意不變**與**既有有效測試斷言零放寬**前提下，執行證據驅動之單點微調或@{if.begin}(config="agents-workflow-coding:subagents", value="auto")**多波次 Wave 閉環**（1～3 路平行盲眼子代理探路 → 獨立盲眼反方假陽性反詰 → 主代理落地與遙測；見 `@{path}("aw.standard://BlindSubagentStandards.md")`）@{if.elif}(config="agents-workflow-coding:subagents", value="manual")**多波次 Wave 閉環**（預設主代理分軸循序內聯探路與反詰自審；僅於開發者顯式指定或呼叫 @{skill}("blind-subagent") 時委派盲眼子代理探路與反方複審）@{if.else}()**多波次純主視窗 Wave 閉環**（`wave-inline`：主代理分波分軸循序探路 → 內聯反詰自檢清單濾除假陽性 → 落地與遙測）@{if.end}()。
- **排除**：需調整業務語意、破壞性重構公開介面或放寬既有測試斷言之變更，改走 `code.full`。

## 核心紅線與可選策略

1. **三項前置自檢＋三軸策略鎖定（`code.perf-preflight`）**：實機取證 ① 測試防護網 100% 通過、② 低雜訊可重現量測、③ 乾淨 Git 隔離分支，並於 `perf_charter.md` 與開發者拍板**探索策略**（既有 Profiling 熱點／錨定模組深審／全倉分 Wave）、**工具模式**（`ast`/`kdb` 快搜／**禁用 `ast`/`kdb` 裸讀防閉路**／混合抽檢）、**審計維度**（效能＋選配 Profiling 埋點完善／BUG／潔淨度）與**執行架構**（@{if.begin}(config="agents-workflow-coding:subagents", value="auto")`wave-subagent`／`single-loop`@{if.elif}(config="agents-workflow-coding:subagents", value="manual")`wave-inline`／按需 `wave-subagent`／`single-loop`@{if.else}()`wave-inline`／`single-loop`@{if.end}()），獲 `[授權啟動]` 後始得開跑。
2. **雙出口與長任務暫態錨定（`code.perf-run`）**：合規等價加速與零開銷剖析埋點走 **Exit A**（`experiment_log.md` 記假設、遙測、`KEEP`/`REVERT`）；觸及 API／語意／放寬測試者零改碼走 **Exit B**（`deferred_audit.md`）。長任務可於隔離分支將 <=15 行目標錨點暫寫於 `AGENTS.md` 受託管區之後（`YSCB_TEMP_LOOP_GOAL`）防壓縮漂移。
3. **終檢回歸與殘留硬守門（`code.perf-review`）**：於 `perf_summary.md` 檢附全量回歸、斷言不變性核查與 Exit B 處置清單，並**強制清除 `YSCB_TEMP_LOOP_GOAL` 暫態區塊**（`gate_perf_review` 硬阻斷殘留），靜待 `[驗收通過]`。

## 啟動與推進方式

1. 依 @{skill}("plan") 判定容器後啟動：
   - 新建計畫：`@{task}("agents-workflow.plan_new") <slug> -s code.perf-loop --model "<Model>"`
   - 既有計畫原地銜接：`@{task}("agents-workflow.plan_add") code.perf-loop --model "<Model>"`
2. 依前沿精讀 `Guide:`（`@{path}("skill://plan/references/code_perf_preflight.md")` → `code_perf_run.md` → `code_perf_review.md`），並以 `@{task}("agents-workflow.plan_check")` 驗證推進。

## 常見踩坑指南 (Gotchas)

- **切勿在三項前置自檢未過或策略未對齊前強行啟動**：`gate_perf_preflight` 會強制退件（`PREFLIGHT_READINESS`），且禁止在無回歸保護下自治改碼。
- **切勿用被審計工具自我探索卻不防閉路**：優化對象即 `ast`/`kdb`/索引底座時，應於前置契約評估啟用 `no-ast-kdb` 或混合裸讀抽檢；亦嚴禁未經授權修改 `tests/` 或殘留 `YSCB_TEMP_LOOP_GOAL` 進入總驗收。
@{if.end}()
