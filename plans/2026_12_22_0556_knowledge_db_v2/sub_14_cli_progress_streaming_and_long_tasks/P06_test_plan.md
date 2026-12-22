# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_14_cli_progress_streaming_and_long_tasks  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元/整合測試 | `CliProgressRenderer` `HUMAN_TTY` 單行 `\r` 麵包屑覆寫＋延遲防閃爍＋結束清行、`AGENT`/`NON_TTY` 固定低頻 Latest-Wins 文字心跳（無 `\r`）、靜默長任務自動心跳、`--json` `stdout` 純淨、Runtime `task_id`/`task_path` 附掛與 SDK `_forward_progress` 純 `ProgressEvent` 還原、`core` 套件/掃描進度回報 | FR-01, FR-02, FR-03, EC-01, EC-02, EC-03 | `dev test core` |
| **FT-02** | 整合測試 | `dev.test`（sandbox/discover/unit/finalize）、`dev.build`/`check`/`release_check` 進度回報有序上報且不破壞既有 CLI/JSON 輸出 | FR-04, EC-02 | `dev test dev` |
| **FT-03** | 整合測試 | `ast.sync` / `parse_files` 批次進度上報（scan $\to$ parse `(c/t)` $\to$ link $\to$ commit）且無效能退化 | FR-05, EC-04 | `dev test ast --all-scopes` |
| **FT-04** | 整合測試 | `kdb.index`（Stage 1 檔案同步＋Stage 2 向量批次嵌入）與 `kdb.docs_check` 批次進度上報且不破壞既有檢索與治理輸出 | FR-06, EC-04 | `dev test knowledge-db --all-scopes` |
| **RT-01** | 靜態與全棧回歸 | `dev check --all --strict` 6/6 0 fails/0 warns、`verify_repo_meta.py` 2/2 PASS、6 模組全量回歸於 `-W error::ResourceWarning` 零錯誤零警告 | NFR-01, NFR-02 | `dev check --all --strict` + `verify_repo_meta.py` + 6 模組 `dev test` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | ext4 `dev test core` 88/88 PASS (18.4s, `-W error::ResourceWarning` 0 err/warn)；含 `test_cli_progress.py`（雙模渲染、防閃爍、清行、Latest-Wins、包絡歸屬與 SDK 過濾、套件／掃描進度） | 2026-12-22 |
| **FT-02** | `Passed` | ext4 `dev test dev` 69/69 PASS (53.2s, `-W error::ResourceWarning` 0 err/warn)；含 `test_progress.py`（`dev.test`/`build`/`check`/`release_check`/`release`）與 `-k "perf_loop or subagents"` 實機命中 2 筆 | 2026-12-22 |
| **FT-03** | `Passed` | ext4 `dev test ast --all-scopes` 37/37 PASS (37.7s, `-W error::ResourceWarning` 0 err/warn)；含 `test_sync_and_parse_files_emit_ordered_throttled_progress` | 2026-12-22 |
| **FT-04** | `Passed` | ext4 `dev test knowledge-db --all-scopes` 22/22 PASS (50.6s, `-W error::ResourceWarning` 0 err/warn)；含 Stage 1/2 批次進度與 `test_docs_check_batch_throttles_progress_every_32_docs` | 2026-12-22 |
| **RT-01** | `Passed` | `dev check --all --strict` 6/6 PASS (0 fails/0 warns)；`verify_repo_meta.py` 2/2 PASS；`aw compile` PASS (`artifacts=80, skills=21, warnings=0`)；`agents-workflow-coding` 8/8 PASS；Pre-UX 盲審 PASS (0 P0 / 0 P1) | 2026-12-22 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows 原生安裝 `core`/`dev`/`ast`/`knowledge-db`/`agents-workflow-coding`@build，執行 `dev check --all --strict`、`verify_repo_meta.py` 與全棧測試，並目視確認長跑測試（如 `dev test`）於終端即時同行刷新進度條、結束後清行不留殘影 | `[測試通過]` | 2026-12-22 Windows 原生 5 模組全綠（`core` 88/88、`dev` 69/69、`ast` 37/37、`kdb` 22/22、`aw-coding` 8/8）；依實機回饋升級 TTY 8 Hz 刷新＋完成行定格保留（`[OK]`/`[FAIL]` `\n`），開發者確認通過結案 |
