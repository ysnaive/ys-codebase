# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Wave 4 (L3 `packaging` 14 檔) 四層繁中意圖標註與確定性內部收斂 (sub_04)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | AST、`symtable` 與活規格靜態守門 | 驗證 `env.md`、`installer.md` 1:1 簽章對齊、零死匯入、零 `Any` 與 100% 繁中 Docstring 覆蓋 | FR-01, FR-02, FR-03 | `python3 -X utf8 -B -W error::ResourceWarning verify_execution_live.py --suite gate0` |
| **FT-02** | 環境池、健康探針、GC 與離線套件引擎雙模測試 | 驗證 `ImmutableVenvPool`、`EnvHealthProbe`、`EnvGarbageCollector`、`OfflinePackageEngine`、Zip 安全回滾與 `UpdateChecker` 雙模 `0 ResourceWarning` | FR-02, FR-03, EC-01, EC-02 | `python3 -X utf8 -B -W error::ResourceWarning verify_execution_live.py --suite metadata_packaging`（含 `-O -B` 與終局全量套件） |

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `-B` (`49.57s`) 與 `-O -B` (`52.16s`) 雙模 `gate0` 全項通過，`core.packaging` 全 14 檔 100% 繁中標註且零死匯入 | 2026-12-04 |
| **FT-02** | `Passed` | `metadata_packaging` 全數通過（`24.37s`，`0 ResourceWarning`） | 2026-12-04 |

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 開發者授權「後續皆直接收斂確定性，非確定性皆先以保留門面收斂內部，先把所有模塊都跑一遍」，由自動化雙模測試守門，免人工逐波停頓互動驗收 | `[跳過/免測]` | 依開發者全域連續推進指令免人工手動操作，待全波次完成後統一審閱 `PKG-C01`～`PKG-C04` 契約候選 |
