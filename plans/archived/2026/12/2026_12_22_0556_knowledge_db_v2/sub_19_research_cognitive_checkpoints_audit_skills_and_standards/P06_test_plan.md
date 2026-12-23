# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_19_research_cognitive_checkpoints_audit_skills_and_standards  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合測試 | `prior_state="pending"` 1st 提示 → `"active"` `docs check` → `"passed"` 非計畫指紋快過，零 SQLite 水位鍵 | FR-01, EC-01, EC-02 | `knowledge-db/tests/test_governance_and_e2e.py` |
| **FT-02** | 單元測試 | `workflows_catalog` 3 欄目錄表（無 `展開步階` 欄） | FR-02 | `agents-workflow/tests/test_foundation_and_markdown.py` |
| **FT-03** | E2E 測試 | `aw.research` 5 步認知斷點停靠、3 節自由正文、無 `code.research`、`RESEARCH_DOMAIN_GUIDES` 注入 | FR-03, EC-02 | `test_base_assets_e2e.py`、`test_plan_engine_and_backlog.py`、`test_aw_coding_gates_and_e2e.py` |
| **FT-04** | E2E 測試 | `code-audit`/`test-audit`/`skill-audit` 4-host 零告警編譯與 `AgentsStandards.md` 漸進式討論紅線 | FR-04, FR-05 | `agents-workflow` & `agents-workflow-coding` 4-host compile |
| **RT-01** | 全量回歸 | 隔離 ext4 全棧建置安裝、`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`aw compile` 0 warn、3 模組 71/71 | NFR-01 | `verify_core_v2_ext4.py knowledge-db agents-workflow agents-workflow-coding` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `knowledge-db` **28/28 PASS**（57.7s，0 ResourceWarning） | 2026-12-23 |
| **FT-02** | Passed | `agents-workflow` **35/35 PASS**（95.2s，0 ResourceWarning） | 2026-12-23 |
| **FT-03** | Passed | `agents-workflow-coding` **8/8 PASS**（111.0s，0 ResourceWarning） | 2026-12-23 |
| **FT-04** | Passed | `aw compile` **91 artifacts / 27 skills / 0 warnings**；`aw workflow list` 5/25/1 | 2026-12-23 |
| **RT-01** | Passed | `dev check --all --strict` **6/6 PASS**（0 fails/0 warns）；`verify_repo_meta.py` **2/2 PASS** | 2026-12-23 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認 `sub_19` 實作成果並裁定 Windows 原生驗收或免測結案 | `[跳過/免測]` | 開發者確認免測結案，以隔離 ext4 6/6 strict check + 71/71 全量測試作為放行基準 |
