# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：下游對接 DX 正交窄門解鎖與 18 份活規格對齊 (sub_06)  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元與安全邊界測試 | 驗證宣告者 `*_through_readonly` 寫刪與重鎖、跨模組共管阻斷 (`READONLY_VIOLATION`)、`import_tree_dereferencing_symlinks` 內部連結攤平與越界攔截 (`SECURITY_GATED`) | FR-01, EC-01, EC-02 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite vfs_storage_space,surface_cli_e2e` |
| **FT-02** | 系統任務與整合測試 | 驗證 `core.schema.inspect` 零機密暴露、`core.env.list` 現役標記與 `site_packages_dirs`、`SpaceClient.reset_cursor` 越權攔截 (`ACCESS_DENIED`)、`ctx.has_foreground_waiters()` 與 `rollback`/`env.repair` 事件 | FR-02, FR-03, EC-03, NFR-01 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite foundation_fs,runtime_daemon,surface_cli_e2e,gate0` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `vfs_storage_space` 與 `surface_cli_e2e` 雙模通過，擁有者穿隧重鎖、共管阻斷與符號連結匯入越界攔截 100% 命中 | 2026-12-04 |
| **FT-02** | `Passed` | `foundation_fs`、`runtime_daemon`、`surface_cli_e2e`、`gate0` 雙模通過，5 組下游 DX 能力與 18 份活規格 AST 1:1 對齊驗證無誤 | 2026-12-04 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 遠端長閉環全自動實作、模擬下游三模組對接場景驗證與規格書盲審收斂 | `[跳過/免測]` | 開發者明確授權先收完收尾並寫回雲端 `repo/main/` 後進入討論與本機驗收 |
