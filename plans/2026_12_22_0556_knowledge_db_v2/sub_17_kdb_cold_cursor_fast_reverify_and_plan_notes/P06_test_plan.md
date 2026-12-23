# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_17_kdb_cold_cursor_fast_reverify_and_plan_notes  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試 | 冷游標去重（略過已索引檔、僅解析新檔、清除已刪檔）、零異動 `ack_cursor`、`to_gen=0` 未掃描空間不清空、`/plans` 寫入保留 `docs_check` 水位 | FR-01, EC-01, NFR-01 | `test_store_and_sync.py::TestStoreVectorsAndTolerance.test_cold_cursor_baseline_dedup_deleted_detection_and_plans_wm_preservation` |
| **FT-02** | 單元測試 | `gate_sync_docs` 首次必檢＋`state == "passed"` 純 `/plans` 異動 0-sync/0-docs_check 快通＋`/docs` 同世代異 `merkle_root` 或升版強制實檢 | FR-02, EC-02, EC-03, NFR-01 | `test_governance_and_e2e.py::TestGovernanceUnit.test_gate_sync_docs_passed_reverify_fast_pass_on_plans_only_and_rechecks_on_doc_edit` |
| **FT-03** | 單元＋E2E | `PlanCheckOutput.passed_notes` 於 CLI 透出 `Note: [<step>] <summary>`、靜態標題抑制零雜訊、子計畫過關實機透出 | FR-03, EC-04 | `test_plan_engine_and_backlog.py::TestPlanEngineAndBacklogE2E.{test_plan_check_output_renders_passed_notes_and_omits_when_empty,test_sub_plan_jit_scaffolding_parent_link_and_close_lifecycle}` |
| **RT-01** | 全量回歸 | `dev check --all --strict`、`verify_repo_meta.py`、`aw compile`、`knowledge-db` 與 `agents-workflow` 全作用域回歸（`-W error::ResourceWarning`） | NFR-01 | Linux ext4 隔離驗證 + Windows 原生實測 |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | Linux ext4 `knowledge-db` 28/28 PASS（0 failed, 0 errors, `50.9s`） | 2026-12-23 07:43 |
| **FT-02** | `Passed` | Linux ext4 `knowledge-db` 28/28 PASS（含同 `gen=1` 異 `merkle_root` 強制重檢斷言） | 2026-12-23 07:43 |
| **FT-03** | `Passed` | Linux ext4 `agents-workflow` 34/34 PASS（0 failed, 0 errors, `81.7s`） | 2026-12-23 07:44 |
| **RT-01** | `Passed` | `dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` 2/2 PASS、`aw compile` 0 warnings（84 artifacts / 25 skills） | 2026-12-23 07:44 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows 原生 `dev build` + `install @build` + `dev check --all --strict` + `verify_repo_meta.py` + `knowledge-db` / `agents-workflow` 全量回歸通過 | `[測試通過]` | Windows 實機全綠（`snap_20261223T074642114496Z_0061`、`dev check` 6/6、`verify_repo_meta.py` 2/2、`aw compile` 0 warn、`knowledge-db` 28/28、`agents-workflow` 34/34） |
