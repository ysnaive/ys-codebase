# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Wave 2 開工前置與零 CLI 膨脹外部版控收口  
> 建立日期：2026-12-19  
> 所屬主計畫：Core 2.0 Wave 1 -> Wave 2 銜接收口  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元 / 邊界測試 | `AccessPolicy` 授權 `storage` 跨模組寫入、維持未授權模組可寫自身 `storage://@/`、鎖死 `config://core/` 與 `storage://core/`、拒絕授權 `config.local`/`storage.local`/`cache` 且 `authorized_readonly_schemes` 排除 `storage`/`config` | FR-01, EC-01 | `dev test core --all-scopes --no-check` (`test_vfs_storage_space.py`) |
| **FT-02** | 單元 / 邊界測試 | `dev check` CWD 規則對 `ws.cwd()`/`uri.abspath()` 零誤殺，並 100% 攔截 `os.path`/`posixpath`/`ntpath`/`from os import path` 與 `pathlib.{Path,PosixPath,WindowsPath}` 類及實例別名；`test_runner.py` 顯式斷言 `launcher_script` 非空 | FR-02, EC-02 | `dev test dev --all-scopes` (`test_checker.py`, `test_runner.py`) |
| **FT-03** | 單元 / 邊界測試 | `yscb.py` `__version__` 方向性比對（遠端較舊／同版回 `False`、新版回 `True`、無版號回退 LF-SHA256）、`UpdateChecker` 同 Major 鎖定、`effective_core` 同批升級相容過濾與 `core@build` 免過濾 | FR-03, FR-04, EC-03, EC-04 | `dev test core --all-scopes --no-check` (`test_metadata_packaging.py`) |
| **FT-04** | 整合 / E2E 測試 | `dev release` 與 `dev index-patch` 寫入 `released_at`、視窗裁剪後自 `versions` 剔除 `yanked: true` 且撤回 `.zip` 仍可淘汰；`list --remote` 降冪最新 5 版並呈現升級候選／緊急度／跨主版；`entrypoint.py` 對 `CRITICAL` 升格 `[CRITICAL UPDATE]` 並限量列摘要 | FR-04, FR-05, EC-04, EC-05 | `dev test dev --all-scopes` (`test_release.py`) & `dev test core --all-scopes --no-check` (`_cli_e2e_suite.py`) |
| **FT-05** | 整合 / E2E 測試 | `status` 輸出 `snapshots`（至多 3 筆）與 `module_drift`（缺目錄／多餘模組／版號不符）；CLI 入口非 `--json` 漂移提示與 `--json`/`restore` 靜音；無變更 `restore` 保留原 `installed_at` 與 `restore --force` `core_mutated`；`quiesce` 租約 `300s` | FR-06, EC-06 | `dev test core --all-scopes --no-check` (`test_metadata_packaging.py`, `_cli_e2e_suite.py`) |
| **RT-01** | 全量回歸與元稽核 | 19 份 Active Living Specs 1:1 對齊 + Python 3.11 f-string 守門 + `dev check dev` 零違規 + Core/Dev 雙邊全量回歸（`-B` 與 `-O -B`、`0 ResourceWarning`、`0 SyntaxWarning`、53+38 SDK 鎖定與 1.x 主線零異動） | NFR-01, NFR-02, NFR-03 | `verify_repo_meta.py` + `dev check dev` + `dev test dev --all-scopes` + `dev test core --all-scopes --no-check` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `dev test core --all-scopes --no-check` (`-B`) 中 `TestVfsStorageSpace` 全數通過；正負向 `storage`/`config://core/`/`storage://core/` 斷言全綠 | 2026-12-19 15:52 |
| **FT-02** | `Passed` | `dev test dev --all-scopes` (`-B` 與 `-O -B`) `55/55` 全綠（含新增 CWD 別名正負測試與 `test_runner.py` 顯式斷言） | 2026-12-19 15:53 |
| **FT-03** | `Passed` | `TestMetadataPackaging.test_update_checker_versioning_and_restore_installed_at` 與既有 `UpdateChecker` 案例全數通過（`-B` & `-O -B`） | 2026-12-19 15:52 |
| **FT-04** | `Passed` | `test_release.py` 驗證 `released_at`、`yanked` 剔除與視窗淘汰全綠；`_cli_e2e_suite.py` 驗證 `[CRITICAL UPDATE]` 限量摘要與 `list --remote` 降冪／升級／跨主版預覽全綠 | 2026-12-19 15:53 |
| **FT-05** | `Passed` | `status` 快照與漂移、CLI 漂移提示／`--json` 與 `restore` 靜音、無變更 `restore` 穩 `installed_at`、`restore --force` 觸發 `CONTROL_STOP`（`core_mutated=True`）與 `CONTROL_QUIESCE` `lease_sec=300.0` 全部實測通過 | 2026-12-19 16:02 |
| **RT-01** | `Passed` | `verify_repo_meta.py`（`-B` & `-O -B`，排除工作區未追蹤 `ast/ast.md` 草案）`[PASS]`；`dev check dev` `27 files, 0 fails, 0 warns`；`dev test dev --all-scopes` `55/55`（`-B` `57.67s` / `-O -B` `58.43s`）；`dev test core --all-scopes --no-check` `121/121`（`-B` `101.96s`）& `core` daily `65/65`（`-O -B` `18.35s`）；`0 ResourceWarning` / `0 SyntaxWarning` | 2026-12-19 15:54 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認本輪 `yscb status`（併入近期快照與模組漂移）、`yscb list --remote`（降冪最新 5 版＋升級／緊急度／跨主版預覽）及 `[CRITICAL UPDATE]` 摘要輸出符合日常開發預期，並確認是否將工作區內未追蹤之 `core_v2/sub_module_design/ast/ast.md` 登記進 `verify_repo_meta.py` `_DRAFT_SPECS` | `[跳過/免測]` | 開發者指示免測直接結案（未異動 `ast/ast.md` 與 `verify_repo_meta.py`） |
