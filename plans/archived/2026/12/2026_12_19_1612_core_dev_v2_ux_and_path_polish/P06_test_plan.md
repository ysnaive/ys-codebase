# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core/Dev 2.0 UX 與本地路徑語意打磨 (`2026_12_19_1612_core_dev_v2_ux_and_path_polish`)  
> 建立日期：2026-12-19  
> 所屬主計畫：None  
> 狀態：Passed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 元稽核與 19 份活規格 1:1 對齊 | 驗證 `core_v2/yscb.py` 純標準庫與型別註解、全 `core_v2/` Python 3.11 f-string 反斜線靜態守門（UTF-8 位元組精確切片）、19/19 Active Living Specs 1:1 雙向對齊（含 `vfs.md`/`config.md`/`sdk.md`/`cli.md`/`composition_and_bootstrap.md`）與 `core_v2/` 零殘留 `.config.local`/`.storage.local` 目錄引用 | FR-01, FR-02, FR-07, NFR-01, NFR-02 | `python3 -B` 與 `-O -B` 執行 `core_v2/verify_repo_meta.py` + 全域正則掃描 |
| **FT-02** | 靜態合規與 Dev 2.0 全量測試 | 驗證 `dev check dev`（0 FAIL / 0 WARN）與 `dev test dev --all-scopes` 全 53 支測試（含 `release/yscb.py.sha256` 輸出與雜湊一致、`storage.local` 事件監聽、`config.local` 沙盒設定、`has_control_chars` 與 Clean-Room 9 步自舉 Dogfooding） | FR-01, FR-03, FR-06, NFR-01, NFR-02 | 隔離沙盒 `-B` 與 `-O -B` 執行 `yscb.py dev check dev` 與 `yscb.py dev test dev --all-scopes` |
| **FT-03** | Core 2.0 Launcher / `self-update` 與 CLI `--help` / 人類輸出 / 延遲匯入 E2E | 驗證同源 `default_provider` 零 `[Launcher Update]` 假陽性、遠端離線拒斥、URL-less `yscb self-update` 依 `local > core > base` 推導並校驗 `.sha256`、Symlink 失敗閉合（exit 4）；`yscb --help` 與 `yscb dev --help` 零 `Command group '...'`、人類分列 `CORE COMMANDS:`/`MODULE COMMANDS:` 與 `AGENT` 精簡模式；`SystemResultView` 人類精簡輸出與 `--json` 契約零變動；`.cache/core/schema_probes.json` 原子寫入與損毀/Symlink fail-open；冷啟動 `yscb` 與 `core.surface.cli` 延遲匯入預算 | FR-03, FR-04, FR-05, FR-06, EC-01, EC-02, EC-03, EC-04, EC-05 | `_cli_e2e_suite.py`（全 6 支 CLI/Bootstrap/Launcher E2E）+ `test_surface_sdk.py`（`test_group_summaries_and_help_rendering`）經 `dev test core --all-scopes --no-check` |
| **FT-04** | Core 2.0 全量 119 支回歸與雙模驗證 | 驗證 Core 2.0 全部 119 支自託管測試（涵蓋 `test_core_architecture` 含 `_CLI_LAZY_IMPORT_ALLOWLIST` 與 0 `SyntaxWarning`、`foundation_fs`、`metadata_packaging`、`surface_sdk`、`surface_cli_e2e_*`、`unplug`、`runtime_daemon_*`、`rc_e2e_*`）與 `-O -B` 最佳化模式 | FR-01, FR-02, FR-03, FR-04, FR-05, FR-06, FR-07, NFR-01, NFR-02 | 隔離沙盒執行 `yscb.py dev test core --all-scopes --no-check`（`-B`）與 `yscb.py dev test core --no-check`（`-O -B`） |
| **FT-05** | Pre-UX 獨立盲眼靜態審查 | 獨立盲眼審查代理全量稽核本計畫 diff、活規格 1:1 對齊、Python 3.11 切片、provider 優先序、Symlink fail-closed 與 1.x 零異動（Round 1 攔截 3 項代碼 BLOCKER + 2 項 ADVISORY 並全部修復，Round 2 確認通過） | FR-01, FR-02, FR-03, FR-04, FR-05, FR-06, FR-07, NFR-01, NFR-02 | Blind Static Reviewer (`9f380b28`) Round 2：`REVIEW_STATUS: PASSED` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `-B` 與 `-O -B` 雙模 `verify_repo_meta.py` 全綠（`[PASS]` launcher/Py3.11 + 19 份活規格 1:1 對齊，`0 ResourceWarning, 0 SyntaxWarning`）；`REMAINING_DOT_LOCAL: []`；母倉 `contribute.json` 與 `yscb.py gitignore sync` 雙列完成（126 rules） | 2026-12-19 |
| **FT-02** | `Passed` | `dev check dev` 雙模 `[PASS] (files=27, contract=ok, fails=0, warns=0)`；`dev test dev --all-scopes` `-B` **`53/53 PASSED`**（`58.09s`）、`-O -B` **`53/53 PASSED`**（`46.57s`），`0 ResourceWarning` | 2026-12-19 |
| **FT-03** | `Passed` | 全部新增與既有關聯 CLI/Bootstrap/Launcher/SDK 測試 100% 通過（含 `yscb status/list/--help/dev --help` 實機輸出驗證、`test_group_summaries_and_help_rendering`、`_verify_local_provider_launcher_update_sync`、`_verify_schema_probes_cache_and_failopen`、`_verify_system_result_view_human_and_json_rendering`、`_verify_cold_lazy_import_budgets`） | 2026-12-19 |
| **FT-04** | `Passed` | `-B` `dev test core --all-scopes --no-check` **`119/119 PASSED`**（`86.10s, 0 failed, 0 errors, 0 skipped, 0 ResourceWarning`）；依 `UX-02` 授權對齊修復前序遺留 POSIX 測試與 `fs/atomic.py:829`、`vfs/provider.py:316` 非 UTF-8 容錯及 Daemon 退出交接競態，`-O -B` 雙模同步全綠 | 2026-12-19 |
| **FT-05** | `Passed` | Pre-UX Blind Static Reviewer Round 2 回報 **`REVIEW_STATUS: PASSED`**（0 BLOCKER / 0 ADVISORY；Round 1 攔截之 UTF-8 切片、provider 優先序、`_BootstrapSecurityError` 重拋與 `composition_and_bootstrap.md:78` 均已修復並複驗） | 2026-12-19 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認本計畫各項 UX 體驗（`yscb --help` / `yscb dev --help` 排版與群組摘要、`yscb status` / `yscb list` 人類輸出、`[Launcher Update]` 零假陽性、`config.local/` 與 `storage.local/` 去 `.` 結構，及選配 Windows 11 實機啟動加速與全量跑測） | `[測試通過]` | 開發者檢視 `HUMAN_TTY` 實機輸出（`yscb --help`/`dev --help`/`install --help`/`status`/`list`/`daemon status`/`file-lock status` 與 `.yscb/` 結構）後確認通過 |
| **UX-02** | 裁定 Linux 實測曝露之 3 支前序已封存計畫（`6c50939` `sub_02`／`047fe69` `sub_06`）遺留 POSIX 舊斷言（`test_vfs_storage_space.py:3169, 3671` 與 `_runtime_daemon_suite.py:2584`）：選擇「本計畫結案前順手對齊修復」或「標記 `[跳過/免測]` 另登 `TODO` 追蹤」 | `[測試通過]` | 開發者授權順手修復；已補齊 `fs/atomic.py:829`、`vfs/provider.py:316` 非 UTF-8 容錯、對齊 3 支 POSIX 測試與 2 處 Daemon 退出交接等待，實測 `dev test core --all-scopes --no-check` 達成 **`119/119 PASSED`** |
