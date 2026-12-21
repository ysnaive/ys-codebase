# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：全場景端到端驗收、外部平權擴充、效能基準與模組文檔收口 (`sub_06_integration_perf_and_docs`)  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 靜態憲法自審 | 驗證 `[DN-AST-01]` 無根 `__init__.py`/無 `ast/`、零 `if language ==`、`manifest.json` 零 `networkx`、`sdk.py` 零違禁原語、`README.md` / `usage_guide.md` / `contributes/agents-workflow.json` 齊備 | FR-01, FR-03 | `test_e2e_scenarios_and_extensions.py::TestAstConstitutionalAudit::test_zero_shadowing_zero_lang_branching_and_docs_present` |
| **FT-02** | 平權擴充整合 | 驗證編譯後 `tasks.index.json` 具備 12 支 CLI 子命令與 `ast.bg_sync` `background_only=True`；外部模組 `parser_task` (`.toy`)、`post_parse_tasks`（`query_regions` 零觸發）與 `aw-markdown`（`extensions=()`）平權運作 | FR-01, EC-01 | `test_e2e_scenarios_and_extensions.py::TestExternalExtensionParityAndContracts::test_compiled_contracts_and_external_donor_parity` |
| **FT-03** | CLI E2E 測試 | 子行程實測 `ast --help`、`outline`、`slice -p skeleton`、`sync --rebuild`、`status`、`find --json` 純度、`hierarchy`/`refs`/`traverse`/`impact`/`callers`/`callees` 與歧義 `callers close` 退出碼 `1` | FR-02, EC-02 | `test_e2e_scenarios_and_extensions.py::TestCli12SubcommandsAndPerfE2E::test_cli_12_subcommands_json_purity_and_exit_codes` |
| **FT-04** | 效能基準測試 | 40 檔 Python 工作區單檔函式體修改驗證 `relink_mode == "body_only"`、`parsed_files == 1`、`rewritten_edge_files <= 1` 與低延遲表現 | FR-02 | `test_e2e_scenarios_and_extensions.py::TestCli12SubcommandsAndPerfE2E::test_body_only_40_files_fast_path_benchmark` |
| **RT-01** | 全量回歸守門 | 驗證 `dev test ast --all-scopes` (25/25)、`dev test dev --all-scopes` (56/56)、`core` Gate 0 (8/8) 與刪檔回歸 (1/1)、`verify_repo_meta.py` 全綠與 `0 ResourceWarning` | NFR-01 | `/tmp` 艙內 `dev test {ast,dev} --all-scopes` + `verify_repo_meta.py` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `TestAstConstitutionalAudit` 通過，零語言特例且文檔/插槽齊備 | 2026-12-21 |
| **FT-02** | `Passed` | `TestExternalExtensionParityAndContracts` 通過，`query_regions` 零觸發 `post_parse_tasks` | 2026-12-21 |
| **FT-03** | `Passed` | 12 支 CLI 子命令、`--json` 純度與 `AMBIGUOUS` 退出碼 `1` 全數通過 | 2026-12-21 |
| **FT-04** | `Passed` | 40 檔工作區 `body_only` 單檔重連通過（`parsed_files=1`, `rewritten_edge_files<=1`） | 2026-12-21 |
| **RT-01** | `Passed` | Windows NTFS `dev test ast --all-scopes` 25/25、`dev test dev --all-scopes` 56/56、`core` Gate 0 (8/8) + `foundation_fs` (12/12) + `surface_sdk` (16/16) + `vfs_storage_space` (20/20)、10 組常駐 Daemon 熱派發實機母倉測試與 `verify_repo_meta.py` 全綠，`0 ResourceWarning` | 2026-12-21 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows NTFS 艙內更新與全量測試：`dev build core --no-check` -> `install core@build --force` -> `dev test ast --all-scopes` (25/25) 與 `dev test dev --all-scopes` (56/56) 全綠、`0 ResourceWarning` | `[測試通過]` | 開發者 Windows 原生 NTFS 實機驗證 25/25 + 56/56 全綠（同步授權修復 Core 2.0 `PROCESSOR_ARCHITECTURE` 白名單 + `[DX-1]` + `[DX-2]`） |
| **UX-02** | 實機 CLI 讀碼體感（含語意 URI `outline`/`slice -p skeleton`、去重複 `class` 前綴與批次缺檔容錯） | `[測試通過]` | Windows 實機確認功能正常，並補跑 10 組常駐 Daemon 熱派發母倉實測與 3 項細部打磨全綠 |
| **UX-03** | 實機 L1 同步與查詢（`ast sync`/`status`/`find`/`callers`/`callees`/`impact`/`hierarchy`/`refs`/`clean` 與專案層 `project/module_source` Contributes 2.0） | `[測試通過]` | Windows 實機 + 10 場景常駐 Daemon 熱派發 87 檔（`rebuild`/`noop`/`body_only`/`contract_relink`/`GATED clean`）全數通過 |
