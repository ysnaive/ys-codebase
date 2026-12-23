# 測試計畫與實機驗收報告 (P06 Test Plan)

> 功能名稱：sub_19_research_cognitive_checkpoints_audit_skills_and_standards  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 模型：Unknown  

---

## 1. 需求追溯與測試覆蓋矩陣 (Traceability Matrix)

| 測試編號 | 對應需求 | 驗證標的與測試案例 | 執行結果 |
| :---: | :---: | :--- | :---: |
| **FT-01** | FR-01, EC-01, EC-02 | `knowledge-db/tests/test_governance_and_e2e.py`（`prior_state="pending"` 1st 提示 → `"active"` `docs check` → `"passed"` 非計畫指紋快過，零 SQLite 水位鍵） | Passed |
| **FT-02** | FR-02 | `agents-workflow/tests/test_foundation_and_markdown.py::test_workflows_catalog_macro_and_skill_kind_trigger_validation`（3 欄目錄表，無 `展開步階` 欄） | Passed |
| **FT-03** | FR-03, EC-02 | `agents-workflow/tests/test_base_assets_e2e.py`、`test_plan_engine_and_backlog.py`、`agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py`（`aw.research` 5 步認知斷點停靠、3 節自由正文、無 `code.research`、`RESEARCH_DOMAIN_GUIDES` 注入） | Passed |
| **FT-04** | FR-04, FR-05 | `agents-workflow` & `agents-workflow-coding` 4-host 編譯零告警驗收（`code-audit`、`test-audit`、`skill-audit` 改名與 0 孤兒參考、`AgentsStandards.md` 漸進式討論紅線） | Passed |
| **RT-01** | NFR-01 | 隔離 ext4 全棧建置安裝、`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`aw compile` 91 產物 / 27 技能 / 0 告警、3 模組全量測試 71/71（0 `ResourceWarning`） | Passed |

---

## 2. 自動化實測紀錄 (Execution Log)

| 執行項目 | 結果 | 關鍵指標 |
| :--- | :---: | :--- |
| `dev check --all --strict` | Passed | 6/6 模組 `fails=0, warns=0` |
| `verify_repo_meta.py` | Passed | 2/2 PASS（0 `ResourceWarning`） |
| `aw compile` | Passed | `targets=antigravity, artifacts=91, skills=27, warnings=0` |
| `aw workflow list` | Passed | `5 workflow(s), 25 step(s), 1 wire(s)` |
| `dev test knowledge-db --all-scopes` | Passed | `passed=28, failed=0, errors=0, skipped=0 (57.7s)` |
| `dev test agents-workflow --all-scopes` | Passed | `passed=35, failed=0, errors=0, skipped=0 (95.2s)` |
| `dev test agents-workflow-coding --all-scopes` | Passed | `passed=8, failed=0, errors=0, skipped=0 (111.0s)` |

---

## 3. 人工與 Windows 原生實機驗收簽核 (UX Sign-off)

- [x] 確認 Windows 原生 `@build`、`install`、`aw release` 與實機驗收結果（[跳過/免測] — 開發者確認免測結案，以隔離 ext4 6/6 strict check + 71/71 全量測試作為放行基準）
