# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Core 2.0 標註後盲審核心邊界修復、單調權限閘門與假綠測試純化  
> 建立日期：2026-12-05  
> 所屬主計畫：無（獨立標準軌計畫）  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：完整收斂 Core 2.0 標註與精簡傘狀計畫完工後 9 路正交盲審檢出之 `P0-01`、`P1` 核心邊界缺陷、耦合註解漂移與假綠測試（涵蓋 `S1`、`S2`、`S3`、`A1`、`A3` 與 `S6`），全程嚴守 `./core_v2/` 潔淨室隔離（1.x `ys_codebase/source/*` 零異動）與 100% Python 標準庫約束：
  1. **外部來源邊界與 VFS 私有權限／配額加固（`S1` + `A2`）**：`ins_resolve_file_uri_to_host_path` 跨平台拒絕所有非迴路 `file://` 主機、`file:////` 與百分號編碼雙斜線 UNC URI；`ins_assert_lexical_unc_same_share`、`surface_helpers` 與 `yscb.py` `--host-dir` 預掃描於任何 `lstat`/`stat` 前攔截異源 `\\server\share`；`config.local://` 寫入、建目、同 Scheme 子樹搬移與跨 Scheme `move` 全數強制 `0o700`/`0o600` 與 Win32 DACL；`import_tree_dereferencing_symlinks` 實作四維配額與無全樹 RAM 緩衝之雙階段指紋驗證；`ScopedVfs.move` 支援同 Scheme `EXDEV` 回退與跨平台目錄碰撞正規化。
  2. **跨行程鎖、監看器、唯讀策略、剖析器與啟動器對齊（`S2`）**：`FileLock` 補齊正向 `_fd_matches_lock_inode` 重開、無空窗升級與 `downgrade_to_shared`；`PollingDirectoryWatcher` 採用 `RLock` 根除回呼內重入 `stop()`+`resync_paths()` 自死結；`ReadonlyPolicy` 移出鎖內路徑匹配；`MemoryTrackingGuard` 導入執行緒安全引用計數；`yscb.py` 對齊 `.xchg` 轉換閘、POSIX inode 核對、`self-update` 工作區鎖、`0o600` 本地組態、`"logs"` 保留字與備份 `finally` 清理。
  3. **非 UTF-8 孤立代理、`BrokenPipeError` 與訊號取消韌性（`S3`）**：`atomic.py` 與 `surface_helpers.py` 安全隔離孤立代理檔名；`profiler.redact_cli_args`、`parser.py`、`entrypoint.py` 與 `yscb.py` 對孤立代理參數於 `--json` 穩定回傳退出碼 `2` 與合法 JSON 錯誤封套；攔截完成後輸出流 `BrokenPipeError` 免污染飛航日誌；擴充 `(SIGINT, SIGTERM)` 取消守衛並阻斷 `factory.py` 已取消請求冷回退重跑。
  4. **`CallerMode` 單調嚴格度格、真實 `contribute.json` 門禁與測試純化（`A1` + `A3` + `S6`）**：`caller_mode.py`、`yscb.py`、`worker_pool.py` 與 `cli.md` 禁止 `is_agent_env` 降級切入 `CI_PIPELINE` 並確保多鍵衝突時 `agent` 嚴格優先於 `ci`；`approval.py` 支援預設 `sys.stdin`/`sys.stderr` 回退、TTY 實體驗證與防 `termios.error`/`BrokenPipeError` 崩潰；`aggregator.py` 與 `surface_helpers.py` 放行非 `readonly` 專案空間引用 `module.source://`（支援座標萬用字元），同時阻斷 `uri_schemes` 保留鍵碰撞與 `readonly` 經 `compose`/第三方模組間接鎖定 `module.source://`；徹底修復 `test_gate0.py` 獨立執行盲區與 `test_metadata_packaging.py` 15 組假綠 Schema 測試。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/packaging/installer/{provider,update_checker}.py` | Modify | 跨平台阻斷非迴路與 UNC `file://`，新增零系統呼叫 `ins_assert_lexical_unc_same_share` 並校準標註 |
| `core_v2/source/core/core/filesystem/vfs/{provider,readonly,scoped}.py` | Modify | `config.local://` `0o700`/`0o600`+Win32 DACL、外部匯入四維配額與零全樹緩衝、跨平台 `move` 與 `EXDEV` 回退、鎖外唯讀匹配 |
| `core_v2/source/core/core/filesystem/fs/{atomic,lock,watcher}.py` | Modify | 孤立代理隔離、`FileLock` 正向 inode 重開與降級、`PollingDirectoryWatcher` `RLock` 重入安全 |
| `core_v2/source/core/core/foundation/profiler.py` | Modify | `_TracemallocGuardState` 執行緒安全引用計數與 `redact_cli_args` 前置孤立代理洗滌 |
| `core_v2/source/core/core/metadata/contributes/{aggregator,surface_helpers}.py` | Modify | 放行非 `readonly` 專案空間 `module.source://` 與 `surrogateescape` 目錄樹雜湊 |
| `core_v2/source/core/core/execution/runtime/worker_pool.py` | Modify | 對齊 `_WORKER_SUPPRESS_DIALECT_MODES`，防止 `ci` 壓制活躍 Agent 方言 |
| `core_v2/source/core/core/surface/cli/{caller_mode,approval,parser,entrypoint}.py` | Modify | 禁 `AGENT` 降級 `CI_PIPELINE`、TTY 驗證與 `tcflush`、孤立代理轉譯 `CODEC_VALIDATION_FAILED`、`BrokenPipeError` 與 `SIGTERM` 韌性 |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | 攔截已取消權杖防止退回冷內核重複執行，校準 `resolve_task_output_type` 標註 |
| `core_v2/yscb.py` | Modify | 對齊 `A1`、`"logs"` 保留字、`0o600` 本地組態、`.xchg`+inode 四鎖、`self-update` 鎖、`backup_dir` `finally`、孤立代理與 `BrokenPipeError` |
| `core_v2/sub_module_design/surface/cli.md` | Modify | 同步更新 `CallerMode` 優先序 1 禁止活躍 Agent 降級切入 `CI_PIPELINE` |
| `core_v2/tests/test_{gate0,foundation_fs,vfs_storage_space,metadata_packaging,surface_cli_e2e}.py` | Modify | 修復獨立 `test_gate0.py` 盲區與真實 `contribute.json` 守門、修復 15 組假綠測試並新增全套邊界回歸測試 |
| `CHANGELOG.md` | Modify | 頂部新增本計畫結案摘要 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：**100% Passed (`18/18` 雙模套件 + 獨立雙模 `test_gate0.py`，`0 ResourceWarning`)**
  - 標準模式 (`-B -W error::ResourceWarning`)：`gate0` (`44.82s`)、`foundation_fs` (`1.34s`)、`vfs_storage_space` (`3.96s`)、`metadata_packaging` (`22.91s`)、`surface_sdk` (`4.98s`)、`unplug` (`6.50s`)、`runtime_daemon` (`21.83s`)、`rc_e2e` (`66.61s`)、`surface_cli_e2e` (`287.24s`) 全數通過。
  - 最佳化模式 (`-O -B -W error::ResourceWarning`)：`gate0` (`46.34s`)、`foundation_fs` (`1.39s`)、`vfs_storage_space` (`3.98s`)、`metadata_packaging` (`32.18s`)、`surface_sdk` (`5.53s`)、`unplug` (`9.95s`)、`runtime_daemon` (`31.79s`)、`rc_e2e` (`84.55s`)、`surface_cli_e2e` (`298.20s`) 全數通過。
- **實機 UX / 人工驗證**：`UX-01` `[測試通過]`（雲端 VM 全套雙模 E2E、PTY 互動確認與空白工作區 CLI 驗證通過，並經冷眼雙盲子代理複審確認 `0 P0 / 0 P1`）。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 已更新 | 已於頂部新增本計畫修復亮點與 `18/18` 雙模驗證紀錄 |
| **中觀 (Meso)** | `docs/<Category>/README.md` | 免更 | 嚴守 `./core_v2/` 潔淨室隔離，1.x `docs/` 維持零異動 |
| **中觀 (Meso)** | `core_v2/sub_module_design/surface/cli.md` | 已更新 | `CallerMode` 單調嚴格度格與實作 1:1 對齊並通過 `Gate 0` 雙向校驗 |
| **中觀 (Meso)** | `docs/<Category>/DESIGN_NOTES.md` | 免更 | 關鍵防禦動機已內化至活規格與源碼 `# Why:` 註解 |
| **微觀 (Micro)** | `core_v2/source/core/core/**/*.py` 函式註解 | 已更新 | 新增輔助函式與校準項目 100% 具備精準繁中契約標註並通過 `Gate 0` |

### 4.2 品質與清理檢核

- [x] **代碼清理**：無死代碼、無除錯 print/log、無工單代號註解噪音、無敷衍之 quick-and-dirty hack。
- [x] **測試完整覆蓋**：所有單元測試、正向對照 Schema 測試與雙模整合測試 100% 通過，無跳過或假綠斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
fix(core-v2): harden UNC/file URI boundaries, monotonic CallerMode gate, lock/watcher concurrency, non-UTF8 resilience, and purify false-green tests
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_05_1120_core_v2_post_annotation_audit_remediation` 驗證 100% Passed（`0 Errors, 0 Warnings`）。
