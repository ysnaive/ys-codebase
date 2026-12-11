# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 遠端同步批次本地複核缺陷修復、潔淨室純化與文檔合規收斂  
> 建立日期：2026-12-11  
> 所屬主計畫：無（獨立 Full Track 計畫）  
> 狀態：Passed  
> 模型：Gemini 4 Neon (High)  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 靜態守門與潔淨室自足性 | 6 域單向 DAG、18 份活規格（含 `fs.md`/`space.md`/`env.md`/`runtime.md`/`composition_and_bootstrap.md`）1:1 對齊、零 `Any`/`print`/`getattr`/`# type: ignore`、全核心與 `core_v2/yscb.py` 零 `SyntaxWarning`、移除 `../ys_codebase/` 耦合改內建 fixture 必跑與 53+38 SDK 鎖定 | FR-01, FR-04, FR-05, EC-01, EC-06, NFR-01, NFR-03 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite gate0` |
| **FT-02** | 基礎原語與訊號／權限測試 | `SignalWakeupGuard` 主執行緒 `install()` 後非主執行緒 `close()` 仍由 `SIGTERM` 終止（修補 `P1-03` 假綠）；`ensure_private_dir` POSIX `os.chmod` 失敗與模擬／實機 Win32 `_WIN_OPEN_PROCESS_TOKEN`/`_WIN_GET_TOKEN_INFO`/`_WIN_SET_NAMED_SECURITY_INFO_W` 失敗 Fail-Closed（`P1-02`）；`walk_nonsymlink_dir_tree(..., skip_non_utf8=False/True)` 孤立代理碼位行為 | FR-03, FR-04, EC-04 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite foundation_fs` |
| **FT-03** | 檔案系統與空間安全測試 | 非 UTF-8 唯讀子目錄遞迴刪除／搬移 Fail-Closed（`READONLY_VIOLATION`/`ACCESS_DENIED`）、非 UTF-8 非唯讀刪除 `ACCESS_DENIED`、`kvfs.move` 非 UTF-8 `ACCESS_DENIED` 與 `PhysicalDirectoryProvider.move` 私有區 `0o600` 收緊；`SpaceRegistry` 擁有者穿隧規則異常 Fail-Closed；`iter_files(pattern=...)` POSIX glob 一致語意（`src/*.py`, `**/*.py`, 區分大小寫 `*.PY`） | FR-03, FR-04, EC-04, EC-06 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite vfs_storage_space` |
| **FT-04** | 組態、快照與套件環境測試 | `OfflinePackageEngine.remove()` 隔離無關損毀 Tier 1 模組並僅物化受影響共享 `venv_group`（`N-1`）；`parse_manifest_dict` 大小寫不敏感拒斥 `MOD_*`（`N-2`）；`ImmutableVenvPool.ensure_env` 持 `env_dir_<dirname>.lock` 共享租約時拒絕驅逐並拋 `ENV_BUILD_FAILED`；`SnapshotVault` 缺少 live 目錄時保留 `.tmp_prev_*` 唯一活資料備份；`restore_snapshot` 失敗時 `tx_guard` 仍回滾 `.config.local` 與 `yscb.config.local.json`（`P1-09`） | FR-02, FR-03, FR-04, EC-02, EC-03, EC-05 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite metadata_packaging` |
| **FT-05** | 執行期效能、ABA 與啟動檔測試 | `is_trusted_core_filename` 原子 Tuple 絕對路徑快取根治 `F-2`（`_verify_global_quiesce_and_controls` 3.0s 門檻未放寬下穩定通過）；Tier 0 `LocalModuleSlotRegistry` 槽位 ABA 併發載入與 `on_init()` 防覆寫／防洩漏；`--boot-file` 正常與 spawn 失敗 0 殘留（`P1-18`）；`dprobe.shared_work` 改以因果事件取代 `<0.43s` 硬牆鐘斷言 | FR-01, FR-03, FR-04, EC-05, NFR-02 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite runtime_daemon` |
| **FT-06** | CLI 端到端、物理拔除與雙模全量回歸 | `core.module.restore` 損毀 `yscb.config.json` 時 Fail-Closed 零誤發 `MODULE_REMOVING`（`N-3`）；`CONTROL_RESUME(reloaded=False)` 後由 `system_module`/`WorkspaceKernel` 補發 `CONTROL_RELOAD`（`P1-10`）；強化非布林 `ci_approve_gated` 明確錯誤碼驗證；`--help` 零 `SyntaxWarning` 空 stderr；15 階段物理拔除、`RC-01`~`RC-08` 與 Python 3.12 `-B`/`-O -B` 雙模全 9 套件驗證 | FR-01, FR-02, FR-03, FR-04, FR-05, EC-01, EC-02, EC-03, EC-04, EC-05, EC-06, NFR-01, NFR-02, NFR-03 | `python3 -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite all` 與 `python3 -O -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite all` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Pass` | Linux Python 3.12.3 `-B` (`41.03s`) 與 `-O -B` (`48.24s`) 雙模全綠，`0 SyntaxWarning`、`0 ResourceWarning` | 2026-12-11 |
| **FT-02** | `Pass` | Linux `-B` (`1.76s` 補測 Win32 失敗分支後覆驗) 與 `-O -B` (`1.71s`) 雙模全綠，`0 ResourceWarning` | 2026-12-11 |
| **FT-03** | `Pass` | Linux `-B` (`5.03s`) 與 `-O -B` (`4.91s`) 雙模全綠，涵蓋非 UTF-8 唯讀／非唯讀／私有搬移與擁有者穿隧，`0 ResourceWarning` | 2026-12-11 |
| **FT-04** | `Pass` | Linux `-B` (`20.19s`) 與 `-O -B` (`38.62s`) 雙模全綠，`0 ResourceWarning` | 2026-12-11 |
| **FT-05** | `Pass` | Linux `-B` (`33.79s`) 與 `-O -B` (`39.43s`) 雙模全綠，`quiesce` 3.0s 門檻未放寬下穩定通過，`0 ResourceWarning` | 2026-12-11 |
| **FT-06** | `Pass` | Linux `-B` 全 9 套件全綠（`surface_cli_e2e` `376.92s`、`unplug` 15 階段 `7.42s`、`rc_e2e` `82.95s`）且 `-O -B` 單次全 9 套件一次全綠（`625.64s`，含 `surface_cli_e2e` `383.84s`、`unplug` `10.44s`、`runtime_daemon` `39.43s`、`rc_e2e` `87.84s`，`0 ResourceWarning`）；Pre-UX 盲眼靜態審查 2 輪收斂獲 `REVIEW_STATUS: PASSED`（`0 BLOCKER, 0 ADVISORY`）；4 份遠端歷史計畫皆通過 `plan verify` | 2026-12-11 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 於 Windows 11 實機拉取變更後執行 `python -O -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite all`，驗證實機 Win32 `ensure_private_dir` DACL 失敗分支（`test_foundation_fs.py`）、`MOD_*` 大小寫不敏感校驗、`provider.py` 零 `SyntaxWarning`、`runtime_daemon` 自動恢復與全 9 套件 `0 ResourceWarning` | `[測試通過]` | 開發者於 Windows 11 Python 3.12 `-O -B -W error::ResourceWarning` 實機分批完成全 9 套件驗證（`gate0` `61.74s`、`foundation_fs` `5.27s`、`vfs_storage_space` `52.05s`、`metadata_packaging` `79.81s`、`surface_sdk` `28.86s`、`surface_cli_e2e` `1148.33s`、`unplug` 15 階段 `14.11s`、`runtime_daemon` `78.03s`、`rc_e2e` `172.72s`，全程 `0 ResourceWarning`），實機期間並一併根治 4 處跨平台缺口與 3 路盲審 14 項疏漏 |
| **UX-02** | 決定是否授權對 4 支受 `agents-workflow/readonly` (`0o444`) 鎖保護之遠端歷史 `changelog.md`（`1238`/`1640`/`1120`/`1738`）執行 `[GATED]` `core file-lock unlock` 完成表頭／時間序整理後以 `file-lock sync` 重鎖（4 計畫目前皆已通過 `plan verify`） | `[測試通過]` | 開發者裁定方案 A 授權解鎖清理；已透過 `core file-lock unlock` 完成 4 支 `changelog.md` 表頭／時區／模型／狀態修正並執行 `core file-lock sync` 重鎖與全數 `plan verify` 通過 |
