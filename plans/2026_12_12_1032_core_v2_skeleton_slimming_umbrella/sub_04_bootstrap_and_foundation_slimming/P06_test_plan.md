# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Bootstrap 組裝根與 Foundation 底座精簡瘦身（`sub_04`）  
> 建立日期：2026-12-13  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 靜態架構守門 (`Gate 0`) | 驗證 6 域單向匯入白名單、0 `Any`/反射/未用匯入、0 `SyntaxWarning`、跨套件 `__all__`（含 `CliDispatcherPort`）與 18 份 Active Living Specs 1:1 簽名雙向對齊 | FR-01, FR-02, FR-06, NFR-02 | `python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite gate0` 及 `-O -B` |
| **FT-02** | 物理拔除測試 (`unplug`) | 自頂而下物理刪除 15 層子系統並於隔離沙盒驗證零反向耦合 | FR-01, FR-02, NFR-01, NFR-02 | `python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite unplug` 及 `-O -B` |
| **FT-03** | 底座與日誌輪替契約 (`foundation_fs`) | 驗證移除 `is_disallowed_reparse_tag` 後 `LogRotator` 基本 Symlink 與祖先目錄防護、3 進程並發輪替無崩潰、`FlightLogRouter` 脫敏清理與實例級 `MemoryTrackingGuard` 巢狀所有權 | FR-03, FR-04, FR-05, EC-01, EC-02, EC-03 | `python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite foundation_fs` 及 `-O -B` |
| **FT-04** | CLI 延遲會期與 E2E (`surface_cli_e2e`) | 驗證 `_LazyCliDispatcherProxy`（`CliDispatcherPort`）延遲建核不提前物化、快速熱 RPC、`sdk/client.py` 基本 Symlink 讀取與全量 `yscb.py` CLI 生命週期 | FR-01, FR-02, FR-03, EC-04, NFR-01 | `python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite surface_cli_e2e` 及 `-O -B` |
| **RT-01** | 全分域與多進程壓測回歸 | 驗證 `vfs_storage_space`、`metadata_packaging`、`runtime_daemon`、`surface_sdk`、`rc_e2e`（`RC-01`~`RC-08`）於 `-B` 與 `-O -B` 雙模零回歸、0 `ResourceWarning` 與 1.x 主線零異動 | FR-01~FR-06, NFR-01, NFR-03 | `python -B` / `-O -B` 執行 `verify_execution_live.py --suite vfs_storage_space,metadata_packaging,runtime_daemon,surface_sdk,rc_e2e` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `-B` 52.67s / `-O -B` 50.49s（修正盲審註解後複測）；全 18 份 Active Living Specs 1:1 對齊、0 `Any`/反射/未用符號、0 `SyntaxWarning` | 2026-12-13 |
| **FT-02** | `Passed` | `-B` 11.28s / `-O -B` 15.64s；15 階段物理拔除零反向耦合全數通過 | 2026-12-13 |
| **FT-03** | `Passed` | `-B` 3.56s / `-O -B` 3.59s；`LogRotator` 3 進程並發輪替、Symlink 攔截、`FlightLogRouter` 與 `MemoryTrackingGuard` 全數通過 | 2026-12-13 |
| **FT-04** | `Passed` | `-B` 634.91s / `-O -B` 934.69s；`_LazyCliDispatcherProxy` 零建核攔截、`CliDispatcherPort`、`sdk/client.py` 與完整 `yscb.py` E2E 雙模全綠（`0 ResourceWarning`） | 2026-12-13 |
| **RT-01** | `Passed` | `-B`（`vfs_storage_space` 20.94s、`metadata_packaging` 66.27s、`runtime_daemon` 45.47s、`surface_sdk` 10.83s、`rc_e2e` 101.53s）與 `-O -B`（合計 342.91s）全數一次通過，0 `ResourceWarning`；`git status` 確認 1.x 主線與 `foundation/{proc,codec}.py` 零異動 | 2026-12-13 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 覆核 `sub_04` 瘦身結果（`core_v2/` 淨刪 477 行，主計畫四刀累計淨刪 11,279 行）以及 `core_v2/handoff.md`、`core_v2/ROADMAP.md` 之架構與 LOC 描述是否符合預期，確認後即進入 `sub_04` P07 與主計畫 `umbrella_overview.md` 總結案。 | `[測試通過]` | 開發者完成 sub_01~sub_04 宏觀 Before/After Review，授權補修 `filesystem/fs/__init__.py:3` 舊 Docstring 後執行總結案與 commit |
