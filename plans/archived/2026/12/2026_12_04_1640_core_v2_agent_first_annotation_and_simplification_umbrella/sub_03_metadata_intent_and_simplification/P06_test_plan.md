# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Wave 3 (L2 `metadata` 14 檔) 四層繁中意圖標註與確定性內部收斂 (sub_03)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | AST、`symtable` 與活規格靜態守門 | 驗證 `config.md`、`contributes.md` 1:1 簽章對齊、無死匯入、無跨協作者私有存取與 100% 繁中 Docstring 覆蓋 | FR-01, FR-02, FR-03, NFR-01 | `python3 -X utf8 -B -W error::ResourceWarning verify_execution_live.py --suite gate0` |
| **FT-02** | 組態矩陣、快照保險庫與擴充點聚合雙模測試 | 驗證 `ConfigStore` 讀寫與機密遮罩、ReDoS 守門、`SnapshotVault` 去重回滾、`ContributesAggregator` 兩階拓撲合併與全倉雙模 `0 ResourceWarning` | FR-02, FR-03, EC-01, EC-02 | `python3 -X utf8 -B -W error::ResourceWarning verify_execution_live.py --suite metadata_packaging`（含 `-O -B` 與終局 `all`） |

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `-B` 與 `-O -B` 雙模 `gate0` 全項通過，`core.metadata` 全 14 檔 100% 具備繁中無歧義標註且零死匯入 | 2026-12-04 |
| **FT-02** | `Passed` | `-B` 與 `-O -B` 雙模 `metadata_packaging` 全數通過（`0 ResourceWarning`） | 2026-12-04 |

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 開發者授權「後續皆直接收斂確定性，非確定性皆先以保留門面收斂內部」並由自動化雙模測試驗收 | `[跳過/免測]` | 開發者已明確授權連續推進，無額外手動 UI 驗收項 |
