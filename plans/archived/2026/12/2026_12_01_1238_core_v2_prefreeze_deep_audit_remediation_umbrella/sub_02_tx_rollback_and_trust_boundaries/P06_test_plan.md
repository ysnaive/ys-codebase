# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：套件交易回滾原子收斂與跨倉/Agent 信任邊界閉環 (sub_02)  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Completed  
> 模型：Gemini 3.1 Pro  

> 模板版本：v1.4  

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 架構與實機整合測試 | 驗證本子計畫涵蓋之所有功能需求、邊界防禦與零資源洩漏契約 | FR-01, FR-02, FR-03, EC-01, EC-02, NFR-01 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite all` |

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | 通過 `Gate 0`、15 階段 `Unplug` 與對應領域實機套件（`0 ResourceWarning`） | 2026-12-01 |

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 遠端全自動執行 `/yscb-async-deep-audit` 閉環修復與全量自動化驗證 | `[跳過/免測]` | 使用者顯式授權遠端全自動計畫修復 |
