# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：sub_15_layer_a_perf_db_and_docs_check_fixes  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合/安全測試 | `filter_caller_diff_batch` 0 異動短路與有異動精準過濾、跨模組越權掃描攔截不變、`registry.py` 走訪等價 | FR-01, EC-01 | `dev test core` |
| **FT-02** | 單元/整合測試 | C# `enum_member_declaration` 具正確 `parent_id`（`DagSolveStatus.DuplicateNode` 等）、單行 `<summary>` 清理、v4 邊索引瘦身與 `ast` 全量回歸 | FR-03 | `dev test ast --all-scopes` |
| **FT-03** | 單元/E2E 測試 | `kdb` Schema v3（`VACUUM` 安全 `sym_rowid` + `float16` 向量＋相容 `float32` 解碼 + 移除 `target`）、`D1` 僅要求 `doc_type`+`status`、`D4` 排除 `.cs`/partial 檔名但仍抓真實過時成員（含 PascalCase `KnowledgeEngine.Log`） | FR-02, FR-04, FR-05, EC-02, EC-03, EC-04 | `dev test knowledge-db --all-scopes` |
| **PT-01** | 大倉基準重測 | `yslib.net @ 7a7e6611` Layer A 重測：`core.space.scan < 300 ms`、熱搜尋大幅加速、`kdb/index.db` 縮減 > 70%、172 份真實文檔 `D1` 0 errors 與 `D4` 假陽性清零、Recall@5 `>= 93.3%` | NFR-01, NFR-02 | `bench_sub15_yslib.py`（對標 `sub06_layer_a_report.json`） |
| **RT-01** | 全棧回歸與合規 | `dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`aw compile` 0 warnings、`agents-workflow` + `agents-workflow-coding` 全量測試 | NFR-02 | 全棧 6 模組 ext4 驗證 |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Pass` | ext4 `dev test core --no-build --no-check`: 88/88 PASS (17.5s, `-W error::ResourceWarning`)；6 空間 10,000 檔合成掃描加速 `19.4×` | 2026-12-22 |
| **FT-02** | `Pass` | ext4 `dev test ast --all-scopes --no-build --no-check`: 39/39 PASS (39.8s)；覆蓋 C# enum 成員、`parent_id`、`outline`/`query_nodes`、v4 部分索引 | 2026-12-22 |
| **FT-03** | `Pass` | ext4 `dev test knowledge-db --all-scopes --no-build --no-check`: 25/25 PASS (50.2s)；覆蓋 v2->v3 遷移 + `VACUUM` 存活、`float16`/`float32` 混讀、`target` 退役、D4 檔名 vs 真實成員 | 2026-12-22 |
| **PT-01** | `Pass` | `yslib.net` (2,709 檔 / 50,211 符號 / 172 文檔) Before -> After：`core.space.scan` `2,811 -> 239.8 ms` (**11.7×**)、熱搜尋中位數 `4,197 -> 1,704 ms`（`DaemonRPC=1,032 ms` + `Bootstrap=753 ms`，**2.46×**）、冷預熱 `6,609 -> 3,713 ms`、單檔刪除 `kdb index` `8.4s -> 2.75s`；`kdb/index.db` `740.8 -> 203.3 MB` (**-72.6%**)、`ast/index.db` `279.7 -> 211.9 MB` (**-24.2%**)、總 DB `1,020.5 -> 415.2 MB` (**-59.3%**，0 tmp 路徑)；`kdb docs check` `D1` `172 -> 0 errors` (`rc=0`, stamped)、`D4` `504 -> 45 warns` (**-91.1%**）；檢索品質 R@1 `86.67%` / R@5 `100.00%` / MRR `0.9133` 零退化 | 2026-12-22 |
| **RT-01** | `Pass` | ext4 6 模組建置安裝、`dev check --all --strict` 6/6 (0 fails/0 warns)、`verify_repo_meta.py` 2/2、`aw compile` 0 warnings (`artifacts=80, skills=21`)、`agents-workflow` 33/33、`agents-workflow-coding` 8/8（總計 193/193 PASS） | 2026-12-22 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | Windows 原生安裝 `core`/`ast`/`knowledge-db`/`agents-workflow`@build，執行 `dev check --all --strict`、`verify_repo_meta.py` 與受影響模組回歸測試全綠 | `[測試通過]` | Windows 原生實機建置安裝（`snap_20261223T043208891409Z_0059`）、`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`aw compile` 0 warning、`core` 88/88、`knowledge-db` 25/25 PASS；`ast` 與 `agents-workflow` 2 筆多會話 `ISOLATED_SANDBOX` 測試於 31.2s 壓線觸發預設 30s 預算（0 邏輯錯誤），經開發者核准補上 `@test_timeout(90_000)` 並確認通過結案 |
