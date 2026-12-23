# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_02_aw_compiler_publisher_and_validator  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試 | 驗證 Stage 1/2 巨集詞法、巢狀 `literal`/`ignore` 豁免、獨佔行吞噬與 `if/elif/else/end` 分支抽取 | FR-01 | `dev test agents-workflow -k test_nested_literal_ignore_and_if_branches` |
| **FT-02** | 單元測試 | 驗證缺少括號、未閉合區間、無頭子句與參數型別錯配之靜態攔截 | FR-01, EC-01 | `dev test agents-workflow -k test_parser_rejects_missing_parens_unclosed_and_type_mismatch` |
| **FT-03** | 整合測試 | 驗證 8 顆官方巨集、多宿主並聯（`antigravity`/`claude`/`opencode`/`codex`）、GFM 表格 `\|` 轉義、5 步前後綴、空檔自動剔除、`scripts/` 可執行、受管子目錄動態 `gitignore`/`readonly` 與 Soft-Unmerge | FR-02, FR-03, FR-04, FR-05, EC-03, EC-04, EC-05, EC-06 | `dev test agents-workflow -k test_multi_target_release_affix_soft_unmerge_and_gitignore` |
| **FT-04** | 整合測試 | 驗證 `if(config=...)` 缺模組前綴 `ERROR` 攔截與孤兒 `references/*.md` `WARN` 報告 | FR-02, FR-03, EC-02, EC-06 | `dev test agents-workflow -k test_compile_gates_reject_bad_config_and_warn_orphan_ref` |
| **FT-05** | 整合測試 | 驗證 `agents-workflow.validate_module_contributes` 源碼覆蓋乾跑編譯，回傳 `WARN` (`AW_ORPHAN_REFERENCE`) 與 `FAIL` (`AW_UNKNOWN_TASK`) | FR-06, EC-06 | `dev test agents-workflow -k test_dev_validator_reports_warn_orphan_and_fail_unknown_task` |
| **FT-06** | 靜態審計 | 驗證 4 模組 `dev check --all --strict` 0 fail / 0 warn 與 `verify_repo_meta.py` 全綠 | NFR-01 | `dev check --all --strict` & `verify_repo_meta.py` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `agents-workflow`: passed=14, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:06 |
| **FT-02** | `Passed` | `agents-workflow`: passed=14, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:06 |
| **FT-03** | `Passed` | `agents-workflow`: passed=14, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:06 |
| **FT-04** | `Passed` | `agents-workflow`: passed=14, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:06 |
| **FT-05** | `Passed` | `agents-workflow`: passed=14, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:06 |
| **FT-06** | `Passed` | `dev check --all --strict` 4/4 PASS + `verify_repo_meta.py` PASS | 2026-12-21 11:06 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | `agents-workflow` 編譯器、發布器與 `dev check` 驗證器自動化全綠，歸入 `sub_05` Windows 原生統一總驗收 | `[跳過/免測]` | 依母傘 `agents_workflow_v2` 批次預授權，中間子計畫自動化全綠即免單步人工驗收直通 |
