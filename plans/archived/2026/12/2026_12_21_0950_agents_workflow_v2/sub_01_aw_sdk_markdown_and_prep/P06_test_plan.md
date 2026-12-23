# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_01_aw_sdk_markdown_and_prep  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合測試 | 驗證 `dev` 外部驗證器回傳 `CheckFinding(severity="WARN")` 時非嚴格通過 (`warn_count=1`)、`--strict` 阻斷 (`ok=False`) | FR-01, EC-01 | `dev test dev -k test_check_validators_contributes_extension_point` |
| **FT-02** | 整合測試 | 驗證 `OPENCODE=1` 偵測回傳 `nouns-opencode` 及 `YscbClient.local` 跨模組 `direct_dependencies` 傳遞 | FR-02, NFR-01 | `dev test core --all-scopes -k test_top_down_15_stage_physical_unplug` |
| **FT-03** | 單元測試 | 驗證 `_byte_patch` 多區間原位替換與越界/重疊/雙零寬插入拒絕 | FR-04, EC-02 | `dev test agents-workflow -k test_byte_patch_and_error_guards` |
| **FT-04** | 單元測試 | 驗證 stdlib YAML `frontmatter` 解析、重複鍵與未展開 `@` 拒絕及無損 `name:` 改寫 | FR-05, EC-03 | `dev test agents-workflow -k test_frontmatter_parse_duplicate_reject_and_rewrite` |
| **FT-05** | 單元測試 | 驗證 `affix` 五步正規化、防疊字冪等、`apply_affix` 豁免、非法前綴與二對一碰撞守門 | FR-05, EC-04 | `dev test agents-workflow -k test_affix_five_step_normalization_and_collision` |
| **FT-06** | 單元測試 | 驗證 `extract_active_requirement_ids` 剝除 code fence、HTML 註解、刪除線與行內反引號 | FR-03, EC-05 | `dev test agents-workflow -k test_extract_active_requirement_ids_strips_noise` |
| **FT-07** | 整合測試 | 驗證 `AW_VERIFY_MARKDOWN_REF` 呼叫 AST 內建 `markdown` 實機檢核章節、`FULL_REWRITE`、佔位符、HTML 註解、H2 切檢、`unchecked_by_section` 與可攜性 `WARN` | FR-06, EC-06, NFR-01 | `dev test agents-workflow --all-scopes` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `dev`: passed=1, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 10:10 |
| **FT-02** | `Passed` | `core`: passed=1, failed=0, errors=0 + `verify_repo_meta.py` PASS | 2026-12-21 10:11 |
| **FT-03** | `Passed` | `agents-workflow`: passed=9, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 10:10 |
| **FT-04** | `Passed` | `agents-workflow`: passed=9, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 10:10 |
| **FT-05** | `Passed` | `agents-workflow`: passed=9, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 10:10 |
| **FT-06** | `Passed` | `agents-workflow`: passed=9, failed=0, errors=0 (`0 ResourceWarning`) | 2026-12-21 10:10 |
| **FT-07** | `Passed` | `agents-workflow`: 4 auto-contract + 5 suite tests 全綠，`dev check --all --strict` 4/4 PASS | 2026-12-21 10:10 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | `agents-workflow` 基礎層與底座微補丁自動化驗證全綠，歸入 `sub_05` Windows 原生統一總驗收 | `[跳過/免測]` | 依母傘 `agents_workflow_v2` 批次預授權，中間子計畫自動化全綠即免單步人工驗收直通 |
