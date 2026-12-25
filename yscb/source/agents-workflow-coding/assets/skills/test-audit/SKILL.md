@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)---
name: test-audit
description: 針對存量 tests/ 目錄執行純唯讀六大病灶體檢（T-01~T-06）與子系統 1:1 歸戶映射審計，落檔 R{NN}_test-audit.md。僅於顯式輸入 @{skill}("test-audit") 時觸發，嚴禁主動觸發。
---

# 存量測試集多面向審計預設 (`test-audit`)

本技能為建立於 @{skill}("workflow-research")（`aw.research`）之上的**純唯讀存量測試集審計預設**，對齊 @{skill}("standards-testing") 六大鐵律，產出「`T-01~T-06` 病灶盤點 + 子系統 1:1 歸戶與刪除映射表」。**本技能只負責唯讀體檢與映射方案落檔，絕不修改或刪除任何測試檔**；拍板後由開發者自由串接 `aw.revision` / `code.full` / `aw.batch` 實施純化。

## 1. 觸發邊界與前置定錨

- **純顯式觸發（B-Strict）**：僅於開發者顯式呼叫 @{skill}("test-audit") 時啟動，嚴禁於一般開發或 `code.p06` 主動觸發。
- **正交邊界**：生產代碼審計用 @{skill}("code-audit")；技能審計用 @{skill}("skill-audit")；日常增量測試與 `code.p06` 守門用 @{skill}("standards-testing")。
- **前置定錨**：未指定範圍時先向開發者確認目標 `tests/` 目錄@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)及審查軌道（主代理內聯或依 @{skill}("blind-subagent") 分批唯讀盲審）@{if.end}()，再啟動 `@{task}("agents-workflow.plan_new") <slug> -s aw.research@test-audit --model "<Model>"`（或原地 `plan add aw.research@test-audit`）。

## 2. 對應 `aw.research` 三步純唯讀審計流程

**強制前置閱讀**：展開掃描前必須先讀取 [references/test-smells-rubric.md](./references/test-smells-rubric.md)。

```markdown
test-audit 三步純唯讀審計檢核表：
- [ ] frame（§1）：確認目標 tests/ 範圍、模組分片與審查軌道，啟動 aw.research@test-audit 寫妥 §1
- [ ] analyze（§2）：盤點全部測試檔與子系統結構 → 對照 T-01~T-06 與 manual-ast 撰寫 1:1 歸戶映射表 → 反向查核每筆擬刪 T-03 項目是否含隱性有效負向案例（T-06）
- [ ] conclude（§3）：呈遞「測試集體檢與 1:1 歸戶映射表」摘要與建議落地軌道至 §3，停靠 WAITING_APPROVAL 等待拍板
```

1. **盤點、診斷與反向核實（`aw.research-analyze`）**：搭配 @{skill}("manual-ast")（`@{task}("ast.outline")` / `@{task}("ast.refs")`）核實被測生產符號現況，逐檔比對 `test-smells-rubric.md` 之 `T-01~T-06`，於 `R{NN}_test-audit.md` `§2` 整理「現有測試檔 → 目標 `test_<subsystem>.*` → 病灶編號 → 歸戶／方法級整併／刪除建議」映射表，並逐一反詰擬刪除項目是否誤傷唯一邊界或負向斷言覆蓋（`T-06`）。
2. **結論收斂與下游銜接（`aw.research-conclude`）**：於 `§3` 彙整建議落地尺度（局部 `aw.revision`／單模組 `code.full`／跨多模組大量清單 `aw.batch`，下游執行期直接引用 `test-smells-rubric.md` 與 @{skill}("standards-testing")，無須重跑本審計），停靠 `[WAITING_APPROVAL]` 後 End Turn。

@{slot}("TEST_AUDIT_STANDARDS")

## 常見踩坑指南 (Gotchas)

- **切勿在 `test-audit` 期間逕行刪除或改寫測試檔**：所有整併與移除動作一律待開發者核定映射表並串接下游工作流後執行。
- **切勿只建議搬檔而不指出方法級重複與空殼斷言**：歸戶映射須同時標明 `T-01` 空殼斷言與重複 Fixture 收斂要點。
- **切勿忽略 `T-03` 過時檔內的隱性有效負向案例**：務必核實擬刪檔案之覆蓋率已被正統子系統測試涵蓋。
@{if.end}()