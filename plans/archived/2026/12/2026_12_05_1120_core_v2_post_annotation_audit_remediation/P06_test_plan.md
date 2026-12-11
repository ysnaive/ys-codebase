# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 標註後盲審核心邊界修復、單調權限閘門與假綠測試純化  
> 建立日期：2026-12-05  
> 所屬主計畫：無（獨立標準軌計畫）  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 靜態守門與母倉組態驗證 | 獨立執行與跑測器雙入口驗證全數 11 測試／啟動模組執行期型別註解、18 份活規格 1:1 對齊，以及真實 `ys_codebase/config/core/contribute.json` 通過 `ContributesAggregator(strict=True)` 並解析出 `project/source` 與 `project/cloud` | FR-05, EC-04, NFR-01 | `PYTHONPATH=core_v2:core_v2/source/core python3 -P -B -W error::ResourceWarning core_v2/tests/test_gate0.py` |
| **FT-02** | 單元與並發邊界測試 | `MemoryTrackingGuard` 多執行緒引用計數、`FileLock` 孤立 inode 重開與 `downgrade_to_shared`、`PollingDirectoryWatcher` 回呼內重入 `stop()`+`resync_paths()` 無死結、POSIX 孤立代理掃描隔離 | FR-03, FR-04, EC-02 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite foundation_fs` |
| **FT-03** | VFS 權限與匯入配額測試 | `config.local://` 寫入与跨 Scheme 搬移 `0o700`/`0o600`、`ScopedVfs.move` 空目錄覆蓋與 `EISDIR`/`ENOTDIR`/`ENOTEMPTY` 對齊、`import_tree_dereferencing_symlinks` 深度超限拋 `SECURITY_GATED` | FR-02 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite vfs_storage_space` |
| **FT-04** | 套件來源與 Schema 真實性測試 | 跨平台拒絕 `file://remotehost/repo`、`file:////evil_smb/share/repo`（`CONFIG_INVALID`）與 `\\\\evil_smb\\share\\repo`（`SECURITY_GATED`）；15 組 ReDoS/`propertyNames`/`prefixItems+uniqueItems` 具備正向對照組與精確拒絕斷言 | FR-01, FR-05 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite metadata_packaging` |
| **FT-05** | CLI 安全閘門、孤立代理與雙模全量回歸 | `CI=true` + Agent 環境下 `YSCB_CALLER_MODE=ci` 維持 `CallerMode.AGENT`；`evaluate_security_gate` 拒絕非 TTY 輸入流；孤立代理 `--json` 回傳退出碼 `2`；`BrokenPipeError` 不覆寫成功退出碼；全 9 大套件於 `-B` 與 `-O -B` 雙模 100% 通過 | FR-04, FR-05, EC-01, EC-02, EC-03, NFR-02 | `python3 -O -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite all` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | 獨立 `-B` 與 `-O -B` 執行 `test_gate0.py` 全數通過（`0 ResourceWarning`），真實 `contribute.json` 嚴格校驗 `0` 錯誤 | 2026-12-05 |
| **FT-02** | Passed | `foundation_fs` 於 `-B` (`1.38s`) 與 `-O -B` (`1.41s`) 100% 通過，`0 ResourceWarning` | 2026-12-05 |
| **FT-03** | Passed | `vfs_storage_space` 於 `-B` (`3.99s`) 與 `-O -B` (`4.05s`) 100% 通過，`0 ResourceWarning` | 2026-12-05 |
| **FT-04** | Passed | `metadata_packaging` 於 `-B` (`22.69s`) 與 `-O -B` (`32.42s`) 100% 通過，15 組正向對照與負向攔截全數命中 | 2026-12-05 |
| **FT-05** | Passed | 全 9 大套件雙模 `18/18` 全綠（`-B`: `gate0` `50.18s`、`surface_sdk` `4.90s`、`surface_cli_e2e` `288.75s`、`unplug` `6.52s`、`runtime_daemon` `21.16s`、`rc_e2e` `66.34s`；`-O -B`: 前 8 套件 `217.99s`、`surface_cli_e2e` `298.05s`，全數 `0 ResourceWarning`） | 2026-12-05 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 雲端 Linux VM 雙模（`-B` 與 `-O -B`）執行全套 9 大驗證套件、獨立 `test_gate0.py` 與模擬空白工作區 `yscb.py init` CLI 煙霧測試，驗證零回歸與 `0 ResourceWarning` | `[跳過/免測]` | 已由代理於雲端 VM 實機完成 `18/18` 雙模全綠驗證與冷眼雙盲複審，非開發者本地端實機驗收（本地端可透過 `python yscb.py gdrive pull` 拉取執行發布前驗收） |
