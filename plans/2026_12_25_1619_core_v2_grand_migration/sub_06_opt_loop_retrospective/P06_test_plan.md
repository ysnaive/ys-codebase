# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | E2E 編譯投影測試（擴充） | 驗證 `agents-workflow-coding:subagents` 三態（`auto`/`manual`/`off`）編譯投影後，`workflow-code-perf-loop/SKILL.md`、`code_perf_{preflight,run}.md`、`perf_charter.tmpl.md`、`perf_experiment_log.tmpl.md` 完整包含三軸策略（`no-ast-kdb`、`Profiling 埋點完善`、`YSCB_TEMP_LOOP_GOAL`），且 `off` 模式零殘留 `wave-subagent`、`BlindSubagentStandards.md`、`子代理` 與未展開 `@{if.` | REV-01 | `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py::TestAwCodingPackagingAndGatesE2E.test_p03_subagents_off_prunes_delegation_keeps_blind_subagent_and_4_hosts_zero_warnings` |
| **ET-01** | E2E 門禁阻斷測試（擴充） | 驗證宿主入口檔 `AGENTS.md` 殘留 `YSCB_TEMP_LOOP_GOAL` 時，`gate_perf_review` 即便在 `perf_summary.md` 已簽核下仍強制回傳 `FAIL [TEMP_GOAL_RESIDUAL]`；移除該暫態區塊後即正常放行 `PASS` | REV-01 | `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py::TestAwCodingPackagingAndGatesE2E.test_code_perf_loop_workflow_and_gates_e2e` |
| **RT-01** | 全軌道回歸與實機投影 | `agents-workflow-coding` 全模組靜態檢核、全軌道 `--all-scopes` 回歸、`@build` 熱部署與 `aw release` 投影零警告 | REV-01 | `dev check agents-workflow-coding --strict --cold`、`dev test agents-workflow-coding --all-scopes -j 2 --cold`、`aw release --force --cold` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 / ET-01 / RT-01** | **Passed** | 首跑 `test_code_perf_loop_workflow_and_gates_e2e` 揭露 `SemanticUri("project://AGENTS.md")` 雙參數建構筆誤，修正為 `SemanticUri("project", filename)` 後全量重跑全綠：`[PASS] agents-workflow-coding (files=5, contract=ok, fails=0, warns=0)`；`[PASS] agents-workflow-coding (passed=11, failed=0, errors=0, skipped=0, 139177.4ms)`；熱部署 `agents-workflow-coding@2.0.0.0.build` 與 `Release completed (targets=antigravity): written=91, unchanged=0, removed=0, unmerged=0, warnings=0`。 | 2026-12-26 10:21 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01** `[跳過/免測]`：開發者審閱 `[REV-01]` 摘要與實機投影結果後明示先收尾結案 `sub_06` 並提交，隨即啟動 `sub_07` 文檔治理歸一調研（已完成 11/11 全軌道自動化測試與 `aw release` 零警告實機核驗）
