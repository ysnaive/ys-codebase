# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：R02 獨立覆核缺陷清零、漏實作規格補齊與全領域回歸測試加固 (sub_05)  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元與整合測試 | 驗證 `ModuleEnv` `close_all_lifo`、`deployer` 備份失敗零誤刪、`engine` `.config.local` 回滾不改 `yscb_root` 權限與 `caller_mode` 本機 Agent 防偽造 CI | FR-01, EC-01 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite surface_sdk,metadata_packaging,surface_cli_e2e` |
| **FT-02** | 領域與熱通道測試 | 驗證 `try_fast_hot_invoke` 零冷內核建構與 `profiler_tree` 合併、Win32 DACL Fail-Closed、`SignalWakeupGuard` `SIGTERM`、`redact_cli_args`、`aggregator`/`services` 快取與 `CONTROL_RESUME` 重載 | FR-02, EC-02 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite foundation_fs,metadata_packaging,runtime_daemon,surface_cli_e2e` |
| **RT-01** | 全套件雙模回歸測試 | 驗證 5 項補齊規格、P2 邊界、`Gate 0` 活規格對齊、15 階段拔除與 `RC-01`～`RC-08` 於標準與 `-O` 雙模 `0 ResourceWarning` | FR-03, EC-03, NFR-01 | `python3 -O -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite all` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `surface_sdk`、`metadata_packaging`、`surface_cli_e2e` 全數通過（`0 ResourceWarning`），4 項 `P0` 專屬回歸斷言 100% 命中 | 2026-12-04 |
| **FT-02** | `Passed` | `foundation_fs`、`vfs_storage_space`、`metadata_packaging`、`runtime_daemon`、`surface_cli_e2e` 全數通過，熱轉發零冷建核與快取失效斷言驗證無誤 | 2026-12-04 |
| **RT-01** | `Passed` | 全 9 大驗證套件於 `-B` 與 `-O -B` 雙模皆 `100% PASS`（`0 ResourceWarning`、零背景例外、零孤兒進程），並完成多輪無記憶規格書盲審收斂與根因收尾 | 2026-12-04 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 遠端長閉環全自動修復、新環境 CLI 煙霧測試與規格書盲審收斂至 P0/P1 清零 | `[跳過/免測]` | 開發者明確授權先收完收尾並寫回雲端 `repo/main/` 後進入討論與本機驗收 |
