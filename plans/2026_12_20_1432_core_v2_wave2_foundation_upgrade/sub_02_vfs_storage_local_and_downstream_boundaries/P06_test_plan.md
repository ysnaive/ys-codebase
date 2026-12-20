# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 `storage.local://` 跨模組唯讀、同倉唯讀邊界對齊與下游契約補強 (`sub_02`)
> 建立日期：2026-12-20
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade
> 狀態：Completed
> 模型：Unknown

> 模板版本：v1.4

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試 | `ScopedVfs` 方案 I 同倉唯讀放行（`storage.local`、別名、`yscb.host` 非機密檔、`module://`、共址工作區不誤殺）與 `resolve_caller_uri` 對齊 | FR-01, EC-01, EC-02, EC-03 | `dev test core --no-check --no-contract -k test_vfs_storage_space` |
| **FT-02** | 單元測試 | `ReadonlyPolicy` POSIX 鎖定/解鎖冪等保留 `+x` 位元（`0o755<->0o555`, `0o644<->0o444`）與 symlink 拒絕 | FR-05, EC-07 | `test_vfs_storage_space::test_readonly_policy_preserves_posix_exec_bits` |
| **FT-03** | 單元測試 | `uri_schemes.config_binding` 支援 `SemanticUri`（正向、`@/`、`owner=="core"`、空值/`!undefined`、越權丟棄）與 `is_control_plane_reserved_path` 2 段有效模組根 | FR-04, FR-02, EC-05, EC-06 | `test_metadata_packaging::test_uri_scheme_config_binding_semantic_uri_and_storage_root_boundary` |
| **FT-04** | E2E 測試 | 同倉跨模組脫敏組態讀（`core.config.{list,get,inspect}`）、寫鎖與跨倉封鎖；`core.uri.{list,resolve,to_uri,check}` 方案 I（含 `module.build://`、共址根與 `.yscb/.yscbignore`）；`core.space.*`（含 2 段模組根與 `host_secret_probe` 隱藏）；`core.tasks.list` (`SDK_ONLY` 結構、過濾、非法 ID 錯誤、零 CLI 暴露) | FR-02, FR-03, FR-06, EC-01, EC-04, EC-08 | `dev test core --no-check --e2e -k test_sdk_cross_module_tasks_index_compilation` |
| **RT-01** | 靜態與架構守門 | Gate 0 DAG 白名單、零 `Any`/`print`/`assert`/票號、`core.surface.sdk` 57 符號鎖、`launcher` 純 stdlib、Py3.11 f-string 相容與 18 份 Core 活規格 1:1 AST 校驗 | FR-07, NFR-01, NFR-02 | `dev test core -k test_core_architecture` + `verify_repo_meta.py --launcher` + 18 Core Living Specs 校驗 |
| **RT-02** | 全量回歸 | Core 全部日常單元套件、Surface CLI E2E 完整回歸、`dev check dev` 與 `dev test dev --all-scopes`（`-O -B -W error::ResourceWarning -W error::SyntaxWarning`） | NFR-01, NFR-03 | `RUN_OPT=1 dev test core --no-check` + `dev test core --no-check --e2e -k test_surface_cli` + `dev check dev` + `dev test dev --all-scopes` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `test_vfs_storage_space` 20/20 passed (0 failed, 0 errors, 0 skipped) | 2026-12-20 15:36 |
| **FT-02** | `Passed` | `test_readonly_policy_preserves_posix_exec_bits` 涵蓋於 `test_vfs_storage_space` 20/20 passed | 2026-12-20 15:36 |
| **FT-03** | `Passed` | `test_metadata_packaging` 11/11 passed (0 failed, 0 errors, 0 skipped) | 2026-12-20 15:36 |
| **FT-04** | `Passed` | `test_sdk_cross_module_tasks_index_compilation` (`--e2e`, `-O -B`) 1/1 passed (5.99s)，完整覆蓋同倉/跨倉組態、URI、Space 與 `core.tasks.list` | 2026-12-20 15:53 |
| **RT-01** | `Passed` | `test_core_architecture` 8/8 passed (18.65s)；`verify_repo_meta.py --launcher` PASS；18 Core Living Specs 1:1 AST parity `18_CORE_SPECS_OK` | 2026-12-20 15:54 |
| **RT-02** | `Passed` | `dev test core --no-check` 70/70 passed (20.02s)；`surface_cli` E2E 14/14 passed (112.17s)；`dev check dev` (27 files, 0 fails/0 warns)；`dev test dev --all-scopes` 55/55 passed (77.96s)；全數 0 `ResourceWarning` / 0 `SyntaxWarning`；Pre-UX 唯讀冷眼盲審最終 `REVIEW_STATUS: PASSED` | 2026-12-20 15:54 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認 `sub_02` 變更邊界（同倉唯讀最小黑名單、`storage.local` 跨模組唯讀、`core.config` 跨模組脫敏讀、`config_binding` `SemanticUri`、`ReadonlyPolicy` `+x`、`core.tasks.list` `SDK_ONLY` 零 CLI 暴露）；可選於 Windows 端執行 `python -O -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite vfs_storage_space --suite metadata_packaging --suite surface_cli_e2e` 或指示免測 | `[跳過/免測]` | 開發者明確指示免測並結案 commit |
