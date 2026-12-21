# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：L1 確定性查詢、多跳圖譜遍歷、併發追平與 12 支 CLI 門面 (`sub_05_l1_query_traverse_and_cli_surface`)  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合測試 | 驗證 `S02` C# `partial` `-m` 合併大綱、`S05` 跨型別撞名 `AMBIGUOUS` (`exit_code=1`)、多載簽名消歧、多型 `callees` `[Implementations: 2]` 與裸選擇器 `slice_parts` | FR-01, FR-02, EC-01 | `test_l1_queries_and_cli.py::TestS02S05QueriesAndSelectors::test_s02_s05_partial_merge_ambiguity_polymorphic_and_bare_slice` |
| **FT-02** | 整合測試 | 驗證 `S07` 冷啟動自動建庫、`1..5` 髒檔零鎖重入自動追平、`>5` 陳舊快照與 `--sync`；`S08` `--min-lines`、`--orphans-only`（含自呼叫排除與 `is_code_edge=1`）、`--status-filter unresolved`、`ast refs` 跨空間 Markdown 引用與 `ast.clean` `GATED` 清除重建 | FR-02, FR-03, EC-02, EC-03, EC-04 | `test_l1_queries_and_cli.py::TestS07S08CatchupAuditAndClean::test_s07_s08_tristate_catchup_audit_refs_and_clean` |
| **RT-01** | 靜態與回歸 | 驗證 `dev check ast` 0 fail / 0 warn、12 支 CLI 合約編譯與全量 21/21 測試 `0 ResourceWarning` | NFR-01 | `dev test ast`（含前置 `dev check ast`） |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `/tmp` 艙內 `dev test ast`（含 `dev check ast` 0 fail / 0 warn）全綠，`0 ResourceWarning` | 2026-12-21 |
| **FT-02** | `Passed` | `/tmp` 艙內 `dev test ast` 21/21 全綠，`0 ResourceWarning` | 2026-12-21 |
| **RT-01** | `Passed` | `dev check ast` 0 fail / 0 warn；`ast@2.0.0.0.build` 46 檔合約編譯通過，21/21 全綠 | 2026-12-21 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows NTFS 實機 12 支 CLI 子命令高信噪比文字渲染體驗 | `[跳過/免測]` | 依長任務授權延後至 `sub_06 P06` 統一驗收 |
