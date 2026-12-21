# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_05_aw_coding_module_and_e2e  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合測試 | 驗證 `agents-workflow-coding` 四宿主全量編譯發布 0 錯 0 警告、21 技能齊備，以及切換 `subagents="off"` 時自動剔除 `exploration-and-delegation.md` 同時保留基座 `blind-subagent` | FR-01, FR-03, FR-04, EC-03 | `dev test agents-workflow-coding -k test_p03_subagents_off_prunes_delegation_keeps_blind_subagent_and_4_hosts_zero_warnings --all-scopes` |
| **FT-02** | 整合測試 | 驗證 `code.research@ipc` 7 步差量織入（`aw.r01_frame` → `aw.r02_evidence` → `code.r_verify_api` → `aw.r03_analyze` → `aw.r04_challenge` → `code.r_impact` → `aw.r05_conclude`）全通 | FR-02, FR-03, FR-04 | `dev test agents-workflow-coding -k test_s01_to_s08_code_full_merged_split_conflict_backprop_p06_and_code_research --all-scopes` |
| **FT-03** | 整合測試 | 驗證 `code.full` 一般化 `P01-04_auto.md` + 獨立 `P05_task.md` 混搭、裂腦衝突 `CONFLICT` 攔截、`P05` `IN_PROGRESS` 與 `BACKPROP` 顯式 `已回寫`、`P06` 追溯/`§2`/`§3` 二元簽核及 `P07` 雙層文檔（無 `CHANGELOG.md`）全通 | FR-02, FR-04, EC-01, EC-02 | `dev test agents-workflow-coding -k test_s01_to_s08_code_full_merged_split_conflict_backprop_p06_and_code_research --all-scopes` |
| **FT-04** | 靜態與契約審計 | 驗證 `core`/`dev`/`ast`/`agents-workflow`/`agents-workflow-coding` 五模組 `dev check --all --strict`（安裝前後均 0 fail / 0 warn）、`agents-workflow` 19/19 與 `agents-workflow-coding` 6/6 全綠及 `verify_repo_meta.py` 通過 | NFR-01 | `dev check --all --strict` & `verify_repo_meta.py` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `agents-workflow-coding`: passed=6, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:48 |
| **FT-02** | `Passed` | `agents-workflow-coding`: passed=6, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:48 |
| **FT-03** | `Passed` | `agents-workflow-coding`: passed=6, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:48 |
| **FT-04** | `Passed` | `dev check --all --strict` 5/5 PASS + `agents-workflow` 19/19 PASS + `verify_repo_meta.py` PASS | 2026-12-21 11:48 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 開發者於 Windows 原生 NTFS 環境執行 `core_v2/` 五模組 `dev check --all --strict`、`dev build` + `install @build`、`dev test agents-workflow --all-scopes`、`dev test agents-workflow-coding --all-scopes`、`verify_repo_meta.py` 及實機 CLI 驗收 | `[測試通過]` | 開發者於 Windows 實機驗收全綠：`agents-workflow` 19/19 PASS、`agents-workflow-coding` 6/6 PASS（修復 `dev/testing/fixtures.py` Windows `MAX_PATH` 260 溢位後重打包重測全綠）、`verify_repo_meta.py` PASS、`aw compile` / `aw workflow show code.research@demo` / `aw list skills` 全數通過 |
