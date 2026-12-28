# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增） | 驗證 `yscb.py`（`DEFAULT_PROVIDER_URL`、`DEFAULT_SELF_UPDATE_URL`）與 `core`（`CLI_DEFAULT_PROVIDER_URL`、`CLI_DEFAULT_SELF_UPDATE_URL`）皆精確指向 `https://dl.ysnaive.com/yscb`（`/yscb.py`）、雙邊同步且實體分離 | FR-01 | `yscb/source/core/tests/test_launcher_audit.py::TestLauncherAudit.test_launcher_and_core_default_urls_sync` |
| **FT-02** | 整合測試（新增） | 驗證 `dev build <mod> --release` 輸出 `module.release://<mod>/<ver>.zip`、排除 `tests/` 與 `.changes/`、不修改 `manifest.json`/`index.json`/`.changes/`，且與 `dev bump` 產出之 `sha256` 100% 位元一致 | FR-02, EC-02 | `yscb/source/dev/tests/test_builder.py::TestDevBuilder.test_build_release_deterministic_no_side_effects_preserves_existing_release_files` |
| **FT-03** | 整合測試（更新） | 驗證 `dev bump`（`DEV_BUMP_REF` / `dev.bump`）完整交易流程、事件發射、留存視窗、回滾、啟動器同步與 `ProgressEvent` 進度回報，以及 `yscb.dev.sdk` 單一契約身分 | FR-03 | `yscb/source/dev/tests/test_release.py`、`yscb/source/dev/tests/test_progress.py::TestDevProgressReporting.test_dev_release_check_and_release_emit_stage_progress`、`yscb/source/dev/tests/test_sdk.py::TestDevSdkPureContract.test_sdk_identity_and_task_refs_alignment` |
| **ET-01** | 邊界測試（新增） | 驗證 `dev build <mod> --release` 不刪除 `module.release://<mod>/` 既有 `index.json` 與歷史 `.zip`，且靜態預檢失敗時不寫入或覆蓋目標 `.zip` | EC-01, EC-02 | `yscb/source/dev/tests/test_builder.py::TestDevBuilder.test_build_release_deterministic_no_side_effects_preserves_existing_release_files` |
| **ET-02** | 安全／負向測試（新增） | 驗證已移除之 `dev release` 回傳非零失敗、`dev bump <mod> --dry-run` 經 `dev.bump_dry_run` 白名單免 `--approve` 直通、非 `--dry-run` 之 `dev bump <mod>` 維持 `[GATED]` 退出碼 4 阻斷 | FR-04, EC-03 | `yscb/source/dev/tests/test_release.py::TestDevReleasePipeline.test_cli_bump_dry_run_allowlist_and_gated_and_removed_release_cmd` |
| **ET-03** | 隔離防回歸測試（新增） | 驗證 `dev/tester.py::_build_worker_env()` 顯式清空 `YSCB_LOCALE=""` 以防宿主工作區語系外洩污染隔離沙盒（DR-S01-01） | NFR-01 | `yscb/source/dev/tests/test_runner.py::TestDevRunnerHelpers.test_worker_env_clears_inherited_host_locale` |
| **RT-01** | 子系統全量回歸 | `core` 模組全量預設軌回歸（含 Auto-Contract 2.0 與 `-W error::ResourceWarning`） | NFR-01 | `python yscb.py dev test core -j 2` |
| **RT-02** | 子系統全量回歸 | `dev` 模組全量預設軌回歸（含 Auto-Contract 2.0 與 `-W error::ResourceWarning`） | NFR-01 | `python yscb.py dev test dev -j 2` |
| **RT-03** | 全倉靜態、技能與文件閘門 | 10 目標嚴格靜態與契約檢核、AW 技能編譯與發布、KDB 託管文檔 `D1`–`D4` 嚴格檢核 | FR-05, NFR-01, NFR-02 | `python yscb.py dev check --all --strict && python yscb.py aw compile && python yscb.py aw release --force && python yscb.py kdb docs check --strict` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `core` 專項與全量回歸皆過（`test_launcher_and_core_default_urls_sync` PASS，驗證雙邊皆為 `https://dl.ysnaive.com/yscb` 與 `/yscb.py`） | 2026-12-28 14:26 |
| **FT-02 / ET-01** | Passed | `test_build_release_deterministic_no_side_effects_preserves_existing_release_files` PASS（確認 `tests/` 與 `.changes/` 排除、`index.json`/舊 `.zip` 零刪改、重複與 `dev bump` 之 `sha256` 100% 相同、失敗不覆蓋） | 2026-12-28 14:27 |
| **FT-03 / ET-02** | Passed | `test_release.py`、`test_progress.py`、`test_sdk.py` 全綠；`dev release` 回傳非零、`dev bump --dry-run` 免權杖退出碼 0、`dev bump` 無權杖回傳退出碼 4 | 2026-12-28 14:27 |
| **ET-03** | Passed | `test_worker_env_clears_inherited_host_locale` PASS，且修正後 `core` 的 `test_wave12_sdk_extensions` 於本倉環境直接恢復全綠 | 2026-12-28 14:26 |
| **RT-01** | Passed | `[PASS] core (passed=114, failed=0, errors=0, skipped=0, 21206.3ms)` | 2026-12-28 14:26 |
| **RT-02** | Passed | `[PASS] dev (passed=80, failed=0, errors=0, skipped=0, 47325.4ms)` | 2026-12-28 14:27 |
| **RT-03** | Passed | 熱部署 `core@build` + `dev@build` + `agents-workflow@build` 後：`dev check --all --strict` 10/10 PASS（0F/0W）；`aw compile` OK（31 skills, 109 artifacts, 0W）；`aw release --force` written=109, 0W；`kdb docs check --strict` 48 託管文檔 0E/0W | 2026-12-28 14:27 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：`[跳過/免測]` 開發者核准免測並將於 `sub_02` 順帶驗收（已由自動化測試與實機 `dev -h` / `dev build dev --release --no-check --json` 煙測覆蓋）
