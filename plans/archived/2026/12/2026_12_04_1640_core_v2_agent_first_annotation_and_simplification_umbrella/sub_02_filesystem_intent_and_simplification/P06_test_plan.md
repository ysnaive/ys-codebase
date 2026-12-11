# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Wave 2 (L1 `filesystem` 21 檔) 四層繁中意圖標註與內部防禦收斂 (sub_02)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | AST 與 Living Spec 靜態守門 | 驗證 `fs.md`、`vfs.md`、`storage.md`、`space.md` 1:1 簽章對齊、無死匯入、無跨協作者私有存取與 100% 繁中 Docstring 覆蓋 | FR-01, FR-02, FR-03, NFR-01 | `python3 -X utf8 -B -W error::ResourceWarning verify_execution_live.py --suite gate0` |
| **FT-02** | 檔案系統、VFS、儲存與空間雙模全量測試 | 驗證原子寫入、跨行程鎖升降級、輪詢監看、ScopedVfs 控制面遮罩、SQLite Authorizer、空間掃描游標與全倉 9 大套件 `0 ResourceWarning` | FR-02, FR-03, EC-01, EC-02 | `python3 -X utf8 -B -W error::ResourceWarning verify_execution_live.py --suite all`（含 `-O -B`） |

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `gate0` 全項通過，且 `core.filesystem` 全 21 檔 `641/641` 模組／類別／函式／方法符號 100% 具備繁中契約標註 | 2026-12-04 |
| **FT-02** | `Passed` | `foundation_fs`、`vfs_storage_space` 與全量回歸套件通過（`0 ResourceWarning`） | 2026-12-04 |

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 開發者審閱拍板 Wave 2 待砍清單（「皆保留 API 但做內部收斂」）並由自動化測試驗收 | `[跳過/免測]` | 使用者已於對話明確拍板執行範圍，底層檔案與 VFS 子系統無額外手動 UI 驗收項 |
