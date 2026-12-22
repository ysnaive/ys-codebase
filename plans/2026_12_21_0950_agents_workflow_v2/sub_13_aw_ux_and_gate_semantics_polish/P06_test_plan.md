# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：AW 2.0 調研步階去數字命名、自由停靠語意標籤與 `/auto` 硬出口守門打磨  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合 / E2E 測試 | 5 調研步階全數更名 `aw.research_{frame,evidence,analyze,challenge,conclude}`，`code.research@ipc` 7 步拓撲順序與無參數 `aw.research` 實例 ID 一致性，全倉零殘留舊命名 | FR-01, EC-03 | `dev test agents-workflow -k test_base_assets` / `test_parameterless_research` & `dev test agents-workflow-coding --all-scopes` |
| **FT-02** | 單元測試 | `PlanGateResult.status_label` 自訂下游語意透傳、`INFO` 等級渲染、空白標籤回退 `[IN_PROGRESS]` 與多門禁合併優先序（無標籤 `IN_PROGRESS` / `FAIL` 抑制 `status_label`） | FR-02, EC-01, EC-02 | `dev test agents-workflow -k test_gate_status_label_and_prior_progress_rendering` |
| **FT-03** | 整合 / E2E 測試 | `aw.discuss`、`aw.research_conclude`、`code.P06` §3 待簽核回報 `status_label="WAITING_APPROVAL"` + `INFO`；`NOT_STARTED` 前置進度摘要與 `run_plan_override` 修復 | FR-03 | `dev test agents-workflow-coding --all-scopes` & `dev test agents-workflow -k test_parameterless_research` |
| **FT-04** | 整合測試 | 物化後 `.agents/skills/auto/SKILL.md` 頂層含 `[WAITING_APPROVAL]` 與禁未檢交卷硬出口守門 | FR-04 | `dev test agents-workflow -k test_base_assets` |
| **RT-01** | 靜態 / 全量回歸 | `dev check --all --strict` 5/5、`aw compile`/`release` 70 產物 0 Warnings、`verify_repo_meta.py` 2/2 與支柱三 Pre-UX 盲審 | NFR-01 | `dev check --all --strict` / `aw compile` / `verify_repo_meta.py` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `agents-workflow-coding` 6/6 全綠、`test_base_assets` (1/1) 與 `test_parameterless_research_revision_gate_and_status_diagnostics` (1/1) 全綠；全倉 `r0[1-5]|check_r0` 0 筆殘留 | 2026-12-21 |
| **FT-02** | `Passed` | `test_gate_status_label_and_prior_progress_rendering` (1/1) PASS（驗證 `AWAITING_CI`、空白回退、多門禁合併抑制規則） | 2026-12-21 |
| **FT-03** | `Passed` | `code.P06` 與 `aw.research_conclude` 皆驗證 `status_label == "WAITING_APPROVAL"` + `INFO` 並通過全部斷言 | 2026-12-21 |
| **FT-04** | `Passed` | `test_base_assets` 驗證物化 `auto/SKILL.md` 含 `[WAITING_APPROVAL]` 與禁假停靠紅線 | 2026-12-21 |
| **RT-01** | `Passed` | `dev check --all --strict` 5/5 (0 fails/warns)、`aw compile`/`release` 70 檔 22 skills 0 Warnings、`verify_repo_meta.py` 2/2、支柱三盲審 (`6a060118`) `REVIEW_STATUS: PASSED` | 2026-12-21 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 於 Windows 原生 NTFS 執行 `agents-workflow --all-scopes` 與 `agents-workflow-coding --all-scopes` 全量 `dev test` 確認全綠並拍板 `P07` 結案 | `[測試通過]` | Windows 實測 `agents-workflow --all-scopes` 28/28 PASS、`agents-workflow-coding --all-scopes` 6/6 PASS（2026-12-21） |
