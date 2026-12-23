# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_13_perf_loop_and_dev_core_todos  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元/E2E 測試 | `code.perf-loop` 註冊與三步階展開、`gate_perf_preflight` 三自檢＋停止條件＋雙態簽核、`gate_perf_run` 雙載體＋未停機 `IN_PROGRESS`＋收官 `PASS`、`gate_perf_review` 回歸證據＋雙態簽核 | FR-01, FR-02, FR-03, EC-01, EC-02 | `dev test agents-workflow-coding --all-scopes` |
| **FT-02** | 整合測試 | `TODO-33` Daemon 活體 `in_flight_tasks`（含 `trace_id`/`task_id`/`elapsed_ms`/`stage`）、`active_locks`（`SERIALIZE`/`PREEMPT` 持有者與等候者明細）、`quiesce_state` 與 `_render_daemon_status` 閒置零噪音／在線呈現 | FR-04, FR-05, EC-03, NFR-02 | `dev test core` |
| **FT-03** | 單元/整合測試 | `TODO-41` `-k` 單關鍵字向下相容、`or`/`and`/`not`/`()` 優先序與大小寫不敏感、詞邊界防誤傷（`order`/`android`/`annotate`）與無效語法沙盒前 fail-fast 報錯 | FR-06, EC-04, EC-05, NFR-02 | `dev test dev` |
| **RT-01** | 靜態與元稽核 | 全倉 6 模組 `dev check --all --strict` 0 fails / 0 warns、`verify_repo_meta.py` 2/2 PASS、`aw compile` 0 warnings、`aw workflow list` 顯示 5 套工作流（含 `code.perf-loop`） | NFR-01 | `dev check --all --strict` + `verify_repo_meta.py` + `aw compile` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | ext4 `dev test agents-workflow-coding --all-scopes` 8/8 PASS (103.6s, `-W error::ResourceWarning` 0 err/warn)；含 `code.perf-loop` 4-host 編譯零警告、EC-01/EC-02、未完工假裁決與 `3 failed` 回歸偵測 | 2026-12-22 |
| **FT-02** | `Passed` | ext4 `dev test core` 80/80 PASS (22.7s, `-W error::ResourceWarning` 0 err/warn)；含 `test_daemon_live_execution_inspection`（活體任務、`SERIALIZE`/`PREEMPT` 鎖與等候者、`QUIESCE` 與閒置零噪音渲染） | 2026-12-22 |
| **FT-03** | `Passed` | ext4 `dev test dev` 66/66 PASS (55.6s, `-W error::ResourceWarning` 0 err/warn)；含 `TestFilterExpr`（優先序/詞邊界/15 種語法錯）與 `test_boolean_filter_expression_selection_and_fast_fail` | 2026-12-22 |
| **RT-01** | `Passed` | `dev check --all --strict` 6/6 PASS (0 fails/0 warns)；`verify_repo_meta.py` 2/2 PASS；`aw compile` PASS (`artifacts=80, skills=21, warnings=0`)；`aw workflow list` 顯示 5 套工作流（含 `code.perf-loop`） | 2026-12-22 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows 原生安裝 `core@build dev@build agents-workflow-coding@build`，執行 `dev check --all --strict`、`verify_repo_meta.py`、`aw compile`、`aw workflow list` 及 `core`/`dev`/`agents-workflow-coding` 回歸測試全綠（並實測 `dev test ... -k "A or B"` 布林篩選有效） | `[測試通過]` | 2026-12-22 Windows 原生全綠：`dev check` 6/6、`verify_repo_meta` 2/2、`aw compile` 0 warnings、`aw workflow list` 5 workflows、`core` 88/88、`dev` 69/69、`aw-coding` 8/8、`-k "perf_loop or subagents"` matched=2 |
