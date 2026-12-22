# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_05_ecosystem_wiring_and_living_spec_promotion  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元/整合測試 | 驗證 `kdb.sync_docs` 於 `code.full` 位於 `code.P06` 後、`code.P07` 前，且編譯後 `registered-spaces.md`、`doc-governance-guide.md` 無裸 `@{task}` / 重複展開 | FR-01, FR-03 | `core_v2/yscb.py aw workflow show code.full` + `test_governance_and_e2e.py` |
| **FT-02** | 單元/整合測試 | 驗證 `core`/`ast`/`agents-workflow`/`knowledge-db` 各自獨立詞典貢獻與 `/docs`、`/plans`、`project/module_source` 空間解析 | FR-02, FR-05 | `test_lexical_and_lexicon.py` + `core_v2/yscb.py kdb status/means` |
| **FT-03** | 單元測試 | 驗證 `ast_tracked` 命中 `SpaceIndexStats.space_id` 不重觸 `ast.sync`，以及空空間查詢回傳友善 `guard_notice` | FR-03, EC-01, EC-02 | `test_store_and_sync.py` + `test_embedding_and_retrieval.py` |
| **FT-04** | 單元/整合測試 | 驗證 `compiler.py` `final_mctx` `donor_tasks_index` 傳遞與未安裝 donor 自訂巨集 dry-run 不誤報 | FR-04, EC-03 | `test_compiler_and_releaser.py` |
| **RT-01** | 跨模組回歸與活規格守門 | `dev check --all --strict` 6/6 全綠、`verify_repo_meta.py` 2/2 全綠、`aw compile` 0 warnings 及 Windows 全受影響模組回歸 | FR-05, NFR-01 | `dev check --all --strict`、`verify_repo_meta.py`、`dev test` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `aw workflow show code.full` 驗證 8 步精準順序（`code.P06 -> kdb.sync_docs -> code.P07`）；`aw release --force` 73 artifacts / 0 warnings，物化 `registered-spaces.md` 與 `doc-governance-guide.md` 無裸 `@{task}` 與重複展開；`TestKdbConstitutionalAudit` 2/2 PASS | 2026-12-22 |
| **FT-02** | `Passed` | `core_v2/` 實機 dogfooding：`kdb status` 顯示 `/docs (1.2)`、`project/module_source (1.0)`、`/plans (0.85)` 3 空間、12 筆 4 模組獨立詞條；`kdb means` 命中 `ScopedVfs`/`SymbolGraph`/`WorkflowGate`/`ManagedDoc`；`kdb search`（人讀＋`[GUARD]`＋`--json`）與 `kdb docs check`（77 篇未託管 0 誤報並簽章 `gen=51`）全綠 | 2026-12-22 |
| **FT-03** | `Passed` | Windows 原生實機驗證 `knowledge-db` 16/16 PASS（含 `test_store_and_sync.py` `ast_tracked`/`ValueDetail`/`timeout=0`/`reuse_vectors=False` 與 `test_embedding_and_retrieval.py` 5/5 空空間 `[GUARD]`／Markdown 首行淨化／8K 省略尾註） | 2026-12-22 |
| **FT-04** | `Passed` | `dev test agents-workflow -k test_uninstalled_donor_reference_task_macro_and_custom_macro_dry_run` 1/1 PASS（0 FAIL findings） | 2026-12-22 |
| **RT-01** | `Passed` | Windows 原生全量回歸：`dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` 2/2 PASS、`core` 78/78 PASS、`ast` 33/33 PASS、`agents-workflow` 29/29 PASS、`agents-workflow-coding` 6/6 PASS、`knowledge-db` 16/16 PASS（合計 162/162 PASS，`0 ResourceWarning`）；終版 Pre-UX 盲審 (`556a8204`) `REVIEW_STATUS: PASSED` | 2026-12-22 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 開發者於 Windows 原生環境執行受影響模組回歸（`core`、`ast`、`agents-workflow`、`agents-workflow-coding`、`knowledge-db`）與 `verify_repo_meta.py` 全綠 | `[測試通過]` | 2026-12-22 Windows 原生 `install knowledge-db@build --force`、`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`ast` 33/33、`agents-workflow` 29/29、`knowledge-db` 16/16（連同 `core` 78/78、`aw-coding` 6/6）全數通過 |
