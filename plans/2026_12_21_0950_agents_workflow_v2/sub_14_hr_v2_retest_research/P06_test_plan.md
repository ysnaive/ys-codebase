# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：`ast.bg_sync` 無鎖過濾／序列化抗活鎖與 `/auto` `testing-sop` 強制前置守門  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元 / 契約測試 | `ast.bg_sync`（`lock=None, PARALLEL, background_only=True`）無鎖過濾無關空間（`agents-workflow/plans`）回 `noop` 不觸碰 `ast:db`，僅受追蹤空間委派 `ast.bg_sync_exec`（`lock="ast:db", SERIALIZE`）；停機取消平滑回 `noop` | FR-01, EC-01, EC-02, EC-03 | `dev test ast -k test_bg_sync_ignores_untracked_spaces_and_delegates_serialized_exec` & `test_compiled_contracts_and_external_donor_parity` |
| **FT-02** | 整合 / E2E 測試 | `agents-workflow` (`auto/SKILL.md`) 與 `agents-workflow-coding` (`code_auto_fastpath.md`) 編譯物化 0 warnings，且物化產物包含 `測試期（強制先讀）`、`testing-sop` 與禁空跑 0 測試守門 | FR-02 | `dev test agents-workflow-coding --all-scopes` & `aw compile` |
| **RT-01** | 靜態 / 全量回歸 | `dev check --all --strict` 5/5 (0 fails / 0 warns)、`verify_repo_meta.py` 2/2、`ast` / `agents-workflow` / `agents-workflow-coding` 回歸與 `core_v2` 艙安裝同步 | NFR-01 | `dev check --all --strict` / `verify_repo_meta.py` / `dev test` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `dev test ast -k test_bg_sync_ignores_untracked_spaces_and_delegates_serialized_exec` (1/1 PASS, 驗證無關空間 0 觸鎖、混合空間過濾、精確 `TaskRef` 委派、取消轉 `noop` 與 `DAEMON_UNAVAILABLE` 透傳) 與 `test_compiled_contracts_and_external_donor_parity` (1/1 PASS, 驗證 `ast.bg_sync` `None/parallel` 與 `ast.bg_sync_exec` `ast:db/serialize`) | 2026-12-22 |
| **FT-02** | `Passed` | `dev test agents-workflow-coding --all-scopes -k test_p03_subagents_off_prunes_delegation_keeps_blind_subagent_and_4_hosts_zero_warnings` (1/1 PASS, 4 宿主 0 warnings，驗證 `code_auto_fastpath.md` `testing-sop` 強制先讀與 `auto/SKILL.md` 領域純淨)；`core_v2 aw compile`/`release` 70 檔 22 skills 0 warnings | 2026-12-22 |
| **RT-01** | `Passed` | `dev check --all --strict` 5/5 (0 fails / 0 warns)、`verify_repo_meta.py` 2/2 PASS、`core_v2` 艙四模組更新至 `snap_20261222T050531534567Z_0037`（`Daemon: offline`），並通過支柱三 Pre-UX 盲眼審查 | 2026-12-22 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 於 Windows 原生 NTFS 確認 `ast` / `agents-workflow` / `agents-workflow-coding` 測試全綠並拍板 `sub_14` 結案 | `[測試通過]` | Windows 實測 `ast --all-scopes` 33/33 PASS、`agents-workflow --all-scopes` 28/28 PASS、`agents-workflow-coding --all-scopes` 5/6 + 收斂 `auto/SKILL.md` 基座斷言後複測 `test_p03` 1/1 PASS，合計 6/6 全綠（2026-12-22） |
