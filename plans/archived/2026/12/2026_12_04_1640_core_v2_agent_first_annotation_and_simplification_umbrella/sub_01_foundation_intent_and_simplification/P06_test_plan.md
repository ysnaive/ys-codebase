# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Wave 1 (L0 `foundation` 7 檔) 四層繁中意圖標註與過度防禦精簡評估 (sub_01)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | AST 與 Living Spec 靜態守門 | 驗證 `foundation.md`、`packaging/env.md` 1:1 簽章對齊、無死匯入、無孤立私有符號與 DAG 單向依賴 | FR-01, FR-02, FR-03, NFR-01 | `PYTHONPATH=.:source/core python3 -B -W error::ResourceWarning tests/test_gate0.py` |
| **FT-02** | 跨領域雙模全量回歸測試 | 驗證 `foundation`、`filesystem`、`metadata`、`packaging`、`execution`、`surface` 全套行為與 `0 ResourceWarning` | FR-02, FR-03, EC-01, EC-02 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite all`（含 `-O -B`） |

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `test_gate0.py` 全項通過，且 `foundation` 7 檔 `512/512` 頂層／類別／方法符號 100% 具備繁中 Docstring | 2026-12-04 |
| **FT-02** | `Passed` | `foundation_fs`、`metadata_packaging`、`runtime_daemon` 與全量套件雙模通過（`0 ResourceWarning`） | 2026-12-04 |

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 開發者審閱拍板 Wave 1 待砍清單（`FND-C01` 留給 `dev`、`FND-C02` 公開整併、其餘全數納入）並由自動化測試驗收 | `[跳過/免測]` | 使用者已於對話明確拍板執行範圍，底層原語無額外手動 UI 驗收項 |
