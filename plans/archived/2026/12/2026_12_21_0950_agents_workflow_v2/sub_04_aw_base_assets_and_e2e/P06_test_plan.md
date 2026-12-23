# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_04_aw_base_assets_and_e2e  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合測試 | 驗證 18 顆通用技能、5 份中央規範、7 份模板與 17 插槽於 `antigravity`/`claude`/`opencode`/`codex` 四宿主下 0 錯誤 0 孤兒警告編譯發布、GFM 表格轉義 `\|`、零 1.x 殘留與零 `CHANGELOG.md` 強制條文 | FR-01, FR-02, FR-03, FR-05, EC-01, EC-02, EC-03 | `dev test agents-workflow -k test_all_18_skills_4_hosts_and_compiled_template_plan_e2e --all-scopes` |
| **FT-02** | 整合測試 | 驗證 `YscbSkillDesignToolStandards.md` `@{literal}`/`@{ignore}` 與 `BlindSubagentStandards.md` `@{include}` 展開正確性，及冪等二次發布 `written == ()` | FR-01, EC-01 | `dev test agents-workflow -k test_all_18_skills_4_hosts_and_compiled_template_plan_e2e --all-scopes` |
| **FT-03** | 整合測試 | 驗證 `aw.research@sync` 攤平節點 ID（`aw.r01_frame`、`aw.r02_evidence`、`aw.r03_analyze`、`aw.r04_challenge`、`aw.r05_conclude`）並以實機編譯後之 `template://RXX_research_report.tmpl.md` 走通 5 步過關閉環 | FR-04, FR-05 | `dev test agents-workflow -k test_all_18_skills_4_hosts_and_compiled_template_plan_e2e --all-scopes` |
| **FT-04** | 靜態審計 | 驗證 4 模組 `dev check --all --strict` 0 fail / 0 warn 與 `verify_repo_meta.py` 全綠 | NFR-01 | `dev check --all --strict` & `verify_repo_meta.py` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `agents-workflow`: passed=19, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:40 |
| **FT-02** | `Passed` | `agents-workflow`: passed=19, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:40 |
| **FT-03** | `Passed` | `agents-workflow`: passed=19, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 11:40 |
| **FT-04** | `Passed` | `dev check --all --strict` 4/4 PASS + `verify_repo_meta.py` PASS | 2026-12-21 11:40 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | `agents-workflow` 全套基座資產多宿主編譯與真實模板 Plan E2E 全綠，歸入 `sub_05` Windows 原生統一總驗收 | `[跳過/免測]` | 依母傘 `agents_workflow_v2` 批次預授權，中間子計畫自動化全綠即免單步人工驗收直通 |
