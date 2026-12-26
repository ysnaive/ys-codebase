# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合／E2E 測試（修改） | 驗證 `agents-workflow` 統一 `aw.{standard,template,plans,archived,roadmap}://`、移除 `standards-docs` 後於無 `knowledge-db` 環境獨立編譯 17 顆基座技能 × 4 宿主 0 warnings | FR-01, FR-02 | `yscb/source/agents-workflow/tests/test_base_assets_e2e.py::TestBaseAssetsAndMultiHostE2E.test_all_16_skills_4_hosts_and_compiled_template_plan_e2e`、`test_compiler_and_releaser.py`、`test_plan_engine_and_backlog.py` |
| **FT-02** | 單元／契約測試（修改） | 驗證 `knowledge-db` 接管 `kdb.docs://`、`/docs`、`ast` `["/docs"]`、`standards-docs` 與 `STANDARDS_DOCS_DOMAIN_GUIDES`，且 `doc_types: []` 開放標籤對未註冊非空 `doc_type` 靜默載入 0 errors | FR-01, FR-02, FR-03 | `yscb/source/knowledge-db/tests/test_governance_and_e2e.py::TestKdbConstitutionalAudit.test_pure_stdlib_zero_default_business_spaces_and_contributes`、`TestGovernanceUnit.test_frontmatter_custom_fields_and_gate_sync_docs_fast_pass` |
| **FT-03** | 單元測試（新增） | 驗證 `checkers` 雙入口共用派發：全倉語料透傳（含 `path_prefixes` 與自訂／空 `docs_root`）、`enabled=False` 跳過、`task=None` 與失敗 RPC 之 Fail-Closed `checker_error:<id>`、`strict` 升級、`CUSTOM_RULE:rule_id` 渲染與 `gate_sync_docs` WARN 透傳／非快通重驗重算 | FR-03, EC-01 | `yscb/source/knowledge-db/tests/test_governance_and_e2e.py::TestGovernanceUnit.test_checkers_dispatch_fail_closed_override_warn_summary_and_reverify` |
| **FT-04** | 單元與 E2E 測試（新增／修改） | 驗證 `agents-workflow-coding` 必選相依 `knowledge-db`（`code.full`/`code.iterate` 織入 `kdb.sync-docs`）與 `run_check_coding_docs` 選項 A 規則：多層 `<Category>`、`related_docs#anchor`、排除根 `README.md`/`_project`/空 `source_paths`、自訂與空 `docs_root`、`--strict` 升級 | FR-04, EC-02 | `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py::TestAwCodingGateUnit.test_check_coding_docs_companion_spec_rules_and_boundaries`、`TestAwCodingGatesAndE2E.{test_code_full_split_auto_and_p06_gates_e2e,test_code_iterate_workflow_e2e_and_duplicate_guard}` |
| **ET-01** | 邊界與負向測試（新增／修改） | 驗證 `testing="off"` 不停用 `kdb.sync-docs` 與 `check_coding_docs`；拒收 `related_docs` 越出工作區之 `..`、絕對路徑 `/` 與外部 URI；`path_prefixes=("./", "/")` 正規化為全倉檢核且目錄邊界不誤跨 `docs/core_v2` | EC-01, EC-02 | `yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py::TestAwCodingGatesAndE2E.test_testing_off_prunes_skills_and_switches_p06_to_manual_verification`、`TestAwCodingGateUnit.test_check_coding_docs_companion_spec_rules_and_boundaries` |
| **FT-05** | 實機治理與零殘留檢核 | 驗證本倉組態移 `"docs"`、25 篇 `docs/` 遷移 `coding.*` 後 `kdb docs check` 回報 `errors=0, warns=5`（5 個正式模組均觸發 `CUSTOM_RULE:coding.missing_spec`），且四模組與 `docs/` 舊 scheme 零殘留 | FR-05, NFR-01 | `python yscb.py kdb docs check --cold`、`python yscb.py aw release --force --cold`、`python yscb.py dev check --all --strict --cold`、`python yscb.py ast grep ...` |
| **RT-01** | 子系統全軌道回歸 | 驗證 4 個受影響模組全量回歸（`Logical` / `Contract` / `E2E`）全數通過零洩漏 | NFR-01 | `python yscb.py dev test {agents-workflow,knowledge-db,agents-workflow-coding,dev} --all-scopes -j 2 --no-build --cold` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `dev test agents-workflow --all-scopes -j 2 --no-build --cold`: `[PASS] agents-workflow (passed=47, failed=0, errors=0, skipped=0, 221928.9ms)` | 2026-12-26 11:58 |
| **FT-02** | Passed | `dev test knowledge-db --all-scopes -j 2 --no-build --cold`（盲審修補重裝後）: `[PASS] knowledge-db (passed=16, failed=0, errors=0, skipped=0, 47043.8ms)` | 2026-12-26 12:08 |
| **FT-03** | Passed | 同上 `knowledge-db` 全軌實測通過（涵蓋 `test_checkers_dispatch_fail_closed_override_warn_summary_and_reverify` 全部正向／Fail-Closed／重驗重算斷言） | 2026-12-26 12:08 |
| **FT-04** | Passed | `dev test agents-workflow-coding --all-scopes -j 2 --no-build --cold`（盲審修補重裝後）: `[PASS] agents-workflow-coding (passed=12, failed=0, errors=0, skipped=0, 178763.4ms)` | 2026-12-26 12:11 |
| **ET-01** | Passed | 同上 `agents-workflow-coding` 全軌實測通過（驗證 `testing="off"` 維持 `kdb.sync-docs` 與 `check_coding_docs`、`../../../` 與絕對路徑拒收、`./` 前綴正規化） | 2026-12-26 12:11 |
| **FT-05** | Passed | `aw release --force`: `written=91, warnings=0`；`dev check --all --strict`: `7/7 PASS (fails=0, warns=0)`；`kdb docs check`: `gen=487, 已檢核託管文檔=25, errors=0, warns=5 [stamped last_docs_check_gen]`；舊 scheme 全倉掃描 `TOTAL_OLD_SCHEME_RESIDUALS=0` | 2026-12-26 12:07 |
| **RT-01** | Passed | `agents-workflow` 47/47、`knowledge-db` 16/16、`agents-workflow-coding` 12/12 全綠；`dev` 78/79（`test_build_and_install_at_build_dogfood` 初次於 `-j 2` I/O 競爭逾時 31.8s > 30s），以 `-j 1` 複驗 `[PASS] dev (passed=1, failed=0, errors=0, skipped=0, 12321.4ms)` 合計 79/79 通過 | 2026-12-26 12:11 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

> **強制二元標定**：嚴禁未獲開發者確認即代為勾選！獲開發者明確拍板後，始可勾選 `- [x]` 並於同行明確標註 `[測試通過]`（實機驗收無誤）或 `[跳過/免測]`（開發者明示免測，或引用母計畫預先批次授權條款）。

- [x] **UX-01**：實機驗證 `python yscb.py kdb docs check`（確認 25 篇 `coding.*` 文檔 `0 ERROR`、5 個模組入口 `CUSTOM_RULE:coding.missing_spec` WARN）、`python yscb.py aw list skills`（確認 `standards-docs` 由 `knowledge-db` 提供且 `aw.*` / `kdb.docs://` 投影正確）及 `python yscb.py dev check --all --strict` 7/7 PASS（[跳過/免測] 開發者明示免測結案）
