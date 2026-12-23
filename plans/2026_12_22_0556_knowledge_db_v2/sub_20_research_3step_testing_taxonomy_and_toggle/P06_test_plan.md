# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_20_research_3step_testing_taxonomy_and_toggle  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | E2E 測試 | `aw.research` 3 步收斂（`frame -> analyze -> conclude`）單回合直通 `WAITING_APPROVAL` 與分步 §1→§2 檢核 | FR-01, EC-03 | `test_base_assets_e2e.py`、`test_plan_engine_and_backlog.py`、`test_aw_coding_gates_and_e2e.py` |
| **FT-02** | E2E 測試 | `AwCodingConfig.testing="off"` 於 4 宿主 0 警告裁剪 `standards-testing`/`test-audit`/`workflow-code-perf-loop` 及 `code_perf_*.md`、`plan_engine` 過濾已裁剪技能、`gate_p06` 免自動化通過與 `gate_perf_preflight` `TESTING_DISABLED` 攔截 | FR-02, FR-03, FR-04, EC-01, EC-02 | `test_aw_coding_gates_and_e2e.py::test_testing_off_prunes_skills_across_4_hosts_and_relaxes_p06_blocks_perf_loop` |
| **RT-01** | 全量回歸與靜態門禁 | 6 模組 `dev check --all --strict`、`verify_repo_meta.py`、`aw compile` 及 `agents-workflow`/`agents-workflow-coding`/`knowledge-db` 全量 `--all-scopes` | NFR-01 | `verify_core_v2_ext4.py agents-workflow agents-workflow-coding knowledge-db` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `agents-workflow` **35/35 PASS**（含 `releaser.py` `target remove claude` 修復，0 fail / 0 ResourceWarning） | 2026-12-23 |
| **FT-02** | Passed | `agents-workflow-coding` **9/9 PASS**（含 4 宿主 `testing="off"` 0 警告裁剪與門禁 E2E，0 fail / 0 ResourceWarning） | 2026-12-23 |
| **RT-01** | Passed | `dev check --all --strict` **6/6 PASS**（0 fails/0 warns）、`verify_repo_meta.py` **2/2 PASS**、`aw compile` **91 artifacts / 27 skills / 0 warnings**、`knowledge-db` **28/28 PASS** | 2026-12-23 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認 `sub_20` 實作成果並裁定 Windows 原生驗收或免測結案 | `[跳過/免測]` | 開發者裁定免測結案，直接回 `sub_06` 準備 Layer B Round 5 實測 |
