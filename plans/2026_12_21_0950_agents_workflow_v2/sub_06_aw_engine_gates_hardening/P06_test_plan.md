# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_06_aw_engine_gates_hardening  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元與整合測試 | 驗證區段限縮掃描、動態佔位符、語意標題／中文否定詞／H3 驗證、可攜性規則、巢狀 `@{literal}`、`skill://` 子檔與 `slot`/`locale` 強化 | FR-01, FR-04, FR-07, FR-08 | `dev test agents-workflow -k test_foundation_and_markdown --all-scopes` |
| **FT-02** | 整合測試 | 驗證 `entry_inject` 磁碟自癒、裁枝技能不進 `.gitignore`、多宿主共享 0 警告、`target --project` 隔離、`[ORPHAN]` 顯示與 `dev_validator` 工作流/巨集校驗 | FR-06, FR-07, FR-08, EC-01 | `dev test agents-workflow -k test_compiler_and_releaser --all-scopes` |
| **FT-03** | 整合測試 | 驗證多次 `handoff` 與回滾免疫、無參 `research`、帳本 `\|` 跳脫、恢復膠囊、`ARCHIVE` 審計列、`plan search --dr`、`roadmap`/`todo` 保留檔攔截與正規化 | FR-02, FR-03, FR-05, FR-07, FR-08, EC-02 | `dev test agents-workflow -k test_plan_engine_and_backlog --all-scopes` |
| **FT-04** | 整合與契約測試 | 驗證 `aw-coding` 無參 `code.research`、`code.P04` checkbox 與 `code.P06` §2 精準判讀、5 模組 `dev check --all --strict` 與 `verify_repo_meta.py` | FR-03, FR-05, NFR-01 | `dev check --all --strict` & `dev test agents-workflow-coding --all-scopes` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `agents-workflow` 26/26 PASS (`0 ResourceWarning`) | 2026-12-21 13:32 |
| **FT-02** | `Passed` | `agents-workflow` 26/26 PASS (`0 ResourceWarning`) | 2026-12-21 13:32 |
| **FT-03** | `Passed` | `agents-workflow` 26/26 PASS (`0 ResourceWarning`) | 2026-12-21 13:32 |
| **FT-04** | `Passed` | `dev check --all --strict` 5/5 PASS + `agents-workflow-coding` 6/6 PASS + `verify_repo_meta.py` PASS | 2026-12-21 13:36 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 軸 A 全量引擎與門禁加固單步實機驗收 | `[跳過/免測]` | 依開發者批次預授權，`sub_06` 自動化回歸全綠直通，統一併入 `sub_07` 完工後於 Windows 原生總驗收 |
