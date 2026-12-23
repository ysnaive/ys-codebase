---
name: test-optimizer
description: 針對存量 tests/ 目錄執行六大病灶體檢（T-01~T-06）、子系統 1:1 歸戶與方法級內聚純化。僅於顯式觸發時執行，嚴禁主動觸發。
---

# 存量測試集六維度體檢與歸戶純化器 (`test-optimizer`)

本技能遵循 @{skill}("plan") 之純 2.0 `Plan × Step × Workflow` 帳本（`plan.md`）與 @{skill}("standards-testing") 六大鐵律，針對既有 `tests/` 目錄執行系統性體檢、碎片檔 1:1 歸戶與方法級內聚純化。

## 1. 觸發邊界與前置定錨

- **純手動觸發（B-Strict）**：僅於開發者顯式呼叫 @{skill}("test-optimizer") 時執行，**嚴禁於一般功能開發或 `code.p06` 過程主動觸發**。
- **正交邊界**：生產業務源碼重構請改用 @{skill}("code-optimizer")；日常增量測試與 `code.p06` 驗收請用 @{skill}("standards-testing")。
- **前置定錨**：未指定範圍時先與開發者確認目標測試目錄@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)及審查軌道（主代理內聯掃描，或依 @{skill}("blind-subagent") 與 `@{path}("standard://BlindSubagentStandards.md")` 派發唯讀盲審子代理掃描）@{if.end}()。
- **禁於子計畫重複嵌套前置審計**：若上游審計報告（如 `R01_test-opt.md`）或 `aw.batch` 批次藍圖已核定歸戶／修復映射清單，各子計畫執行純化時直接引用 [test-smells-rubric.md](./references/test-smells-rubric.md) 與 @{skill}("standards-testing") 實施，**嚴禁**在每個子計畫重複嵌套 `code.research@test-opt`。

## 2. 三步純化收斂流程

**強制前置閱讀**：執行盤點前必須先讀取 [references/test-smells-rubric.md](./references/test-smells-rubric.md)。

```markdown
test-optimizer 三步檢核表：
- [ ] 步驟 1：啟動 code.research@test-opt，對照 T-01~T-06 與 manual-ast 掃描目標 tests/ 落檔 R01_test-opt.md 並跑 @{task}("agents-workflow.plan_check")
- [ ] 步驟 2：於 aw.research-conclude 呈遞「測試集體檢與子系統 1:1 歸戶映射表」與刪除清單，立即 End Turn 等待開發者核定
- [ ] 步驟 3：(獲出口 ① 核定) 按規模三級分流（<= 100 LOC 走 aw.revision／單模組深度純化走 code.full／跨多模組或大量清單走 aw.batch 拆分子計畫），執行檔案級 1:1 歸戶、方法級內聚整併、移除碎片檔與全量零殘留回歸，最終 aw.close 結案
```

### 步驟 1：立項掃描與六大病灶盤點 (`code.research@test-opt`)

1. 執行 `@{task}("agents-workflow.plan_new") <slug> -s code.research@test-opt` 建立計畫與 `plan.md` 帳本。
2. 搭配 @{skill}("manual-ast")（`@{task}("ast.outline")` / `@{task}("ast.refs")`）核實被測生產符號現況，逐檔比對 `test-smells-rubric.md` 之 **`T-01` ~ `T-06`** 六大病灶，落檔 `R01_test-opt.md`（對齊五節結構：`§2` 含 **`API`** 被測子系統與公開契約對應表、`§4` 含 **`衝擊`** 測試覆蓋率與移除風險預檢、`§5` 含三出口與待確認勾選），執行 `@{task}("agents-workflow.plan_check")`。

### 步驟 2：歸戶映射表確認守門（強制 End Turn）

對話僅呈遞精簡映射表摘要卡片（列明「現有測試檔 → 目標 `test_<subsystem>.*` → 涉及 `T-01~T-06` 病灶 → 整併／刪除動作」與三出口選項；帳本：`plan.md`），**立即 End Turn 等待開發者拍板**，未核定前嚴禁刪除或改寫任何測試檔。

### 步驟 3：無損歸戶、方法級內聚整併與零殘留回歸

獲開發者確認出口 ① 後，按規模三級分流啟動實施：局部微調（`<= 100 LOC`）原地執行 `@{task}("agents-workflow.plan_add") aw.revision`；單模組深度純化原地執行 `@{task}("agents-workflow.plan_add") code.full`；跨多模組或大量病灶清單改走 **`aw.batch`**（`@{task}("agents-workflow.plan_new") <batch_slug> -s aw.batch` 或原地追加 `aw.batch`），按數量級與病灶類型拆分子計畫批次巡航：
1. 依 @{skill}("standards-testing") 與 `@{locale}("agent_tool.file_edit")` 將有效案例遷移至對應 `test_<subsystem>.*`，同步執行**檔案級 1:1 歸戶**與**方法級內聚整併**（合併同 API 零碎微型單斷言測試為完整情境測試、去重 Fixture／Mock、補齊 `T-06` 負向斷言）。
2. 徹底移除被整併碎片檔與 `T-03` 墓碑檔，透過 `@{locale}("agent_tool.run_command")` 執行全系統回歸確認 100% Passed 且 `git status` 零殘留污染，收尾追加並過站 `aw.close` 結案。

@{slot}("TEST_OPTIMIZER_STANDARDS")

## 常見踩坑指南 (Gotchas)

- **切勿在步驟 2 確認映射表前逕行刪除測試檔**：碎片檔移除與案例整併須經開發者審閱拍板，避免誤刪具隱性覆蓋價值的邊界案例。
- **切勿只搬檔案不做方法級整併與斷言純化**：整併 `T-02` 碎片檔時須一併清理 `T-01` 空殼斷言與重複 Setup，而非單純複製貼上拼成巨無霸檔案。
- **切勿因刪除 `T-03` 過時測試而順手抹除有效負向案例**：刪前須透過 @{skill}("manual-ast") 與測試盤點確認目標 API 的正向與負向覆蓋率（`T-06`）不降反升。
