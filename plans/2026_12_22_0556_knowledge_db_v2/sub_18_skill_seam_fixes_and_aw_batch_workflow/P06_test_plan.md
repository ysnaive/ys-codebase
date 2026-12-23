# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_18_skill_seam_fixes_and_aw_batch_workflow  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | E2E / 單元測試 | `aw.batch` 完整生命週期：`batch-plan` 佔位符/空表/英文空表阻斷與簽核過站、動態 `plan insert aw.sub-plan@s1`、`batch-review` 0 子計畫阻斷、空 §3 阻斷、英文空延後表放行、部分佔位符 `deferred_issues.md` 阻斷、`DI-01` vs `DI-010` 精確 ID 檢核與 `aw.close` 封口 | FR-04, EC-01, EC-02, EC-03, EC-04 | `test_plan_engine_and_backlog.py::test_aw_batch_workflow_gates_deferred_issues_and_full_lifecycle` |
| **FT-02** | E2E 編譯測試 | 4 宿主（`antigravity`/`claude`/`opencode`/`codex`）實編零警告：`live_skill_count=19`、`workflow-batch` 與 `manual-yscb-dev` 0 未解算巨集、3 份新模板發布、`AGENTS.md` 含 `/manual-yscb-cli` 第 4 條路由、`auto/SKILL.md` 領域手冊與批次豁免條款 | FR-02, FR-04, FR-05, FR-06, EC-05, NFR-01 | `test_base_assets_e2e.py::test_all_16_skills_4_hosts_and_compiled_template_plan_e2e` |
| **FT-03** | 契約 / 單元測試 | `dev` 模組 `manual-yscb-dev` 註冊宣告（`kind=manual, trigger=passive`）、`< 140` 行、純 2.0 `@{task}` 巨集、`@build`/`[GATED]`/`--approve=` 守門與 `dev` 全模組回歸 | FR-05, NFR-01 | `dev/tests/test_checker.py::test_manual_yscb_dev_skill_declaration_and_asset_invariants` + `dev test dev` |
| **FT-04** | 治理 / E2E 測試 | `knowledge-db` `/manual-kdb` 原生探索與 `find`/`grep` 攔截詞、`MANUAL_AST_TOOLS` Stage 0 銜接、`agents-workflow-coding` `P07_walkthrough.tmpl.md` v2 `IDLE`/`aw.close`/`kdb.sync-docs Note:`、`code_research_guides.md` 雙條件 `kdb search` 與 `test-optimizer`/`code-optimizer` `aw.batch` 出口與防嵌套 | FR-01, FR-03, FR-07, NFR-01 | `knowledge-db/tests/test_governance_and_e2e.py` + `agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py` |
| **RT-01** | 全倉靜態與元檢核 | 6 模組 `dev check --all --strict`、`verify_repo_meta.py`、`aw compile`（27 skills / 91 artifacts / 0 warnings）、`aw workflow list`（6 workflows / 27 steps / 3 wires）與 0 `ResourceWarning` | EC-05, NFR-02 | `verify_core_v2_ext4.py dev knowledge-db agents-workflow agents-workflow-coding` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `agents-workflow --all-scopes`：`passed=35, failed=0, errors=0, skipped=0`（93.9s，隔離 Linux ext4，0 `ResourceWarning`） | 2026-12-23 |
| **FT-02** | `Passed` | 同 `agents-workflow` 全量回歸通過；4 宿主實編 `live_skill_count=19`、`0 warnings`；Pre-UX 盲審 `REVIEW_STATUS: PASSED`（0 P0/0 P1/0 P2） | 2026-12-23 |
| **FT-03** | `Passed` | `dev` 全量回歸：`passed=70, failed=0, errors=0, skipped=0`（66.2s，隔離 Linux ext4，0 `ResourceWarning`） | 2026-12-23 |
| **FT-04** | `Passed` | `knowledge-db --all-scopes`：`passed=28, failed=0`（56.0s）；`agents-workflow-coding --all-scopes`：`passed=8, failed=0`（114.7s，0 `ResourceWarning`） | 2026-12-23 |
| **RT-01** | `Passed` | `dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` 2/2 PASS、`aw compile` OK（91 artifacts / 27 skills / 0 warnings）、`aw workflow list` 6 workflows / 27 steps / 3 wires | 2026-12-23 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows 原生環境執行 `dev build` + `install @build --force` + `aw release`（物化新版 `core_v2/AGENTS.md` 與 27 份 `core_v2/.agents/skills/`）+ 全檢與 4 模組實機測試全綠 | `[測試通過]` | Windows 原生安裝 `snap_20261223T094031745773Z_0062`、`aw release` 0 warnings（91 產物）、`aw compile` 27 skills / 0 warnings、`dev test agents-workflow -k "batch or all_16_skills"` 2/2 PASS |
