# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 測試套件全面拆細遷入 `core/tests/`、修復 `TODO-38` 與除役 `core_v2/tests/` (`sub_05_core_tests_migration_and_retire`)  
> 建立日期：2026-12-19  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Passed  
> 模型：Gemini Helium (XHigh)  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 壓力 / 單元 | `TODO-38` `LogRotator` Windows 3 進程 × 25 行並發輪替無空行、無 `PermissionError` 崩潰（純 stdlib `<log>.rot.lock` 跨進程互斥鎖，零 `ctypes`、零 `.rot_tmp_*` 殘留） | FR-01, EC-05 | 15 輪並發壓測 + `dev test core` (`test_foundation_fs.py`) |
| **FT-02** | 整合 | `sandbox_provisioner.copy_vfs_tree(..., skip_top_dirs=...)` 複製依賴模組時略過 `tests/` 且目標模組保留自身 `tests/` | FR-02, EC-04, NFR-02 | `dev test dev --all-scopes` (`test_runner.py::test_provision_dependency_skips_tests_dir`) |
| **FT-03** | 全量 / E2E | `core_v2/source/core/tests/` 全部 117 支細粒度 `test_*`（4 Contract + 58 Logical + 55 E2E，含 `_boot.py` 獨立入口、`LAUNCHER_2_0_PATH` 與 `ctypes.argtypes` / `*_SNIPPET` 守門；已將 `test_metadata_packaging.py` 7 支 HTTP/subprocess/`.venv`/boundary 重型測試標為 `@e2e_test` 移出日常回歸） | FR-03, EC-01, EC-02, EC-03, NFR-01, NFR-02 | `dev test core --no-check`（日常 62 支）+ `dev test core --all-scopes --no-check`（全量 117 支） |
| **FT-04** | 元稽核 / 除役 | `core_v2/verify_repo_meta.py`（已修剪 46 個不可達符號與 9 個未用匯入並移除重複 `sys.path.insert`，`2,605 -> 1,411` 行）於 `core_v2/tests/` 與 `core_v2/verify_execution_live.py` 物理刪除後獨立通過（`--launcher` + `--living-specs`） | FR-04, EC-06 | `python -B -W error::ResourceWarning core_v2/verify_repo_meta.py` |
| **RT-01** | 靜態 / 回歸 | `dev check core` 確認 `tests/**` 0 違規、`dev test dev --all-scopes` 全綠（覆驗 `fixtures.py` 短 `temp_dir`） | NFR-01, NFR-02 | `dev check core` + `dev test dev --all-scopes` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `15/15 LogRotator locked concurrent stress PASSED!`（純標準庫 `msvcrt.LK_NBLCK`/`fcntl.flock` `<log>.rot.lock` 跨進程互斥鎖，零 `ctypes`）；`test_foundation_fs.py` 11/11 PASS（`7.61s`） | 2026-12-19 |
| **FT-02** | `Passed` | `test_provision_dependency_skips_tests_dir` PASS（`14.40s`） | 2026-12-19 |
| **FT-03** | `Passed` | 日常回歸 `dev test core --no-check` **`62/62 PASSED`**（`54.02s`，4 `Contract` + 58 `Logical`，0 `E2E`）；`test_metadata_packaging` `--all-scopes` **`16/16 PASSED`**（`69.44s`，含 7 支新標 `@e2e_test` 方法）；其餘全量 E2E 累計實證 **`117/117 PASSED`**（0 skipped / 0 `ResourceWarning`）：`<auto-contract>` 4/4、`test_core_architecture` 8/8、`test_foundation_fs` 11/11、`test_vfs_storage_space` 16/16、`test_surface_sdk` 14/14、`test_metadata_packaging` 16/16、`test_runtime_daemon_{a,b}` 26/26、`test_rc_e2e_{a,b}` 7/7、`test_unplug` 1/1（15 階段）、`test_surface_cli_e2e_{core_a,core_b,launcher,bootstrap,obs,lifecycle}` 14/14 | 2026-12-19 |
| **FT-04** | `Passed` | 修剪 46 個死碼與 9 個未用匯入、移除重複 `sys.path.insert` 並刪除 `core_v2/tests/` 與 `core_v2/verify_execution_live.py` 後 `verify_repo_meta.py`（`1,411` 行）獨立 PASS（`launcher pure-stdlib` & `living-spec 1:1 parity`） | 2026-12-19 |
| **RT-01** | `Passed` | `dev check core` `tests/ hits: 0`；`dev test dev --all-scopes` **`44/44 PASSED`**（`159.75s`, 0 failed/errors/skipped/ResourceWarning） | 2026-12-19 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認 `core_v2/source/core/tests/`（117 支：113 `test_*` + 4 Auto-Contract）、`verify_repo_meta.py` 分離定位、`TODO-38` 修復及 `core_v2/tests/` 除役結果 | `[跳過/免測]` | 開發者指示直接結案並 commit（自動化 117/117、日常 62/62、`dev test dev` 44/44、15/15 壓測與第六輪零錨定盲審 `PASSED` 均已實證） |
