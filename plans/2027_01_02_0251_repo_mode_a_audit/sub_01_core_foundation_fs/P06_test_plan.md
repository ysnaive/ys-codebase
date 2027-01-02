# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2027-01-02  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :---: | :--- |
| **FT-01** | 單元測試（新增／修改） | 驗證 `ConditionalValueRedactionRule` 宣告式命令槽位規則、自訂規則注入，以及未注入 `FlightLogRouter` 預設仍自動脫敏 `config set --value` 密鑰 | FR-01 | `yscb/source/core/tests/test_foundation.py::TestFoundation.test_conditional_value_redaction_and_uninjected_flight_log` |
| **FT-02** | 單元測試（修改） | 驗證 `primitives`/`env_policy`/`json_strict`/`glob_matcher` 四軸拆分後公開值物件、`HOST_CONTROL_FILENAMES`、`now_utc_and_epoch_ms` 與線性多星號 Glob 行為等價 | FR-02, FR-03 | `test_foundation.py::TestFoundation.test_value_objects_and_env_policy`、`test_foundation_glob_and_prefreeze_regressions` |
| **FT-03** | 單元測試（新增） | 驗證 `observability.streams` 多執行緒隔離、巢狀 `allow_interactive_tty` 引用計數、`fileno()`/`buffer` 拒絕對外暴露及 TTY 讀寫輔助 | FR-06 | `test_foundation.py::TestFoundation.test_observability_streams_and_tty_isolation` |
| **FT-04** | 單元測試（歸位／新增） | 驗證覆蓋掛載最嚴格寫入守門、`open_read`、`read_json` 代理與深度上限、跨 Provider 搬移、`.git`/`config.local` 權限與非 UTF-8 唯讀防護已 1:1 歸位至 VFS 套件 | FR-05, FR-06 | `test_vfs.py::TestVfs.test_covering_mounts_local_isolation_and_read_json`、`test_vfs_move_git_and_cross_provider`、`test_vfs_import_concurrent_and_non_utf8` |
| **FT-05** | 單元測試（歸位） | 驗證 SQLite Authorizer、FTS5 + `schema_version` 虛擬表快取與 Windows 4 斜線 UNC 唯讀 URI 已歸位至 Storage 套件且零存取私有連線屬性 | FR-05, FR-06 | `test_storage.py::TestStorage.test_authorizer_fts5_unc_and_vtab_cache` |
| **FT-06** | 單元測試（歸位／重構） | 驗證工作區 `contribute.json` 錨定 `project://env` 與 `.gitignore` 物化（遷出純靜態架構測試）、`walker.os.scandir` Mock 靶點及空間效能不變量 | FR-05, FR-06 | `test_space.py::TestSpace.test_workspace_contribute_anchored_env_and_gitignore_sync`、`test_gitignore_rules_and_colocated_control_guards`、`test_space_temp_guard_config_hash_and_canon_patch`、`test_incremental_patch_paths`、`test_space_performance_invariants` |
| **ET-01** | 邊界／異常測試（新增） | 驗證 `errors` 致命碼與 4 子類還原、`ProgressEvent`/`DeadlineGuard` 越界逾時、`env_policy` 方言與 CI/Agent 判定、`decrement_ref_count` 與 `invoke_observer_safely` 例外隔離 | EC-01, FR-06 | `test_foundation.py::TestFoundation.test_errors_cancel_and_env_policy_boundaries` |
| **ET-02** | 邊界／異常測試（新增） | 驗證 `FileLock.upgrade_to_exclusive` 雙讀端升級 `.upg` 閘拋 `ILLEGAL_LOCK_REENTRANCY`、等待取消拋 `TaskCancelledException`、跨執行緒 `release()`、`atomic_write_stream`、`read_nofollow_regular_bytes(max_bytes)`、`resolve_contained_child_dir` 與 `try_acquire_contained_lock` | EC-01, FR-06 | `test_fs.py::TestFs.test_filelock_upgrade_cancel_and_atomic_stream_boundaries` |
| **ET-03** | 邊界／異常測試（新增） | 驗證 `VfsEchoGuard` 非法 TTL／過期清理／LRU 淘汰、`ScopedVfs()` 未鑄造 `RuntimeError`、`read_json` 逾 4MiB 拋 `PAYLOAD_TOO_LARGE`、`VfsStat`/`ReadonlySyncResult` 拒 `bool` 混充，以及 POSIX 快路徑補呼 `os.set_blocking(fd, True)` 與 `os.set_inheritable(fd, False)` | FR-04, EC-01 | `test_vfs.py::TestVfs.test_vfs_echo_guard_dto_and_posix_fast_path_boundaries` |
| **ET-04** | 邊界／異常測試（新增） | 驗證 `WriteTransaction.delete_watermark` 冪等、離租操作拋 `TEARDOWN_ERROR`、SQL `int64`/`NaN`/`Inf` 拒參、`stg_open_readonly_connection` 唯讀強制、`BlobVault` CAS 自癒／裸 64 hex 查詢／檔名碰撞拋 `STORAGE_CORRUPT` | FR-05, EC-01 | `test_storage.py::TestStorage.test_storage_leases_params_and_blob_vault_boundaries` |
| **ET-05** | 邊界／異常測試（新增） | 驗證 `SpaceRegistry.is_watch_dir_pruned`、`SpcCapturedRegistryView.match_path` 外部目錄 Symlink 零穿透、`readonly_factory` 損毀動態空間降級最小唯讀閉包，以及 `SpaceScanner.clean()` 全域與孤兒清理 | FR-04, EC-01 | `test_space.py::TestSpace.test_space_watch_pruner_captured_view_symlink_degraded_ro_and_clean` |
| **RT-01** | 靜態與契約檢查 | 全倉 10 模組嚴格靜態規則、契約編譯與純靜態微核心 DAG／型別／無狀態方法審計 | NFR-01 | `python yscb.py dev check --all --strict` |
| **RT-02** | 子系統與全量回歸 | 本次異動之 6 支核心套件及 `core` 預設軌道全量沙盒回歸（含 `-W error::ResourceWarning`） | NFR-01 | `python yscb.py dev test core -k "test_core_architecture or test_foundation or test_fs or test_vfs or test_storage or test_space" -j 2` 與 `python yscb.py dev test core -j 2` |
| **RT-03** | 建置與文件閘門 | Track A `@build` 建置、本地熱部署、AST 索引重連與全倉託管文檔 `D1`–`D4` 靜態檢核 | NFR-01 | `python yscb.py dev build core`、`python yscb.py install core@build --force`、`python yscb.py ast sync`、`python yscb.py kdb docs check` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **RT-01** | [測試通過] | `dev check core --strict` 與 `dev check --all --strict` 10/10 模組全數通過（`core`: `files=189, contract=ok, fails=0, warns=0`；其餘 9 模組全數 `fails=0, warns=0`）。 | 2027-01-02 14:29 |
| **FT-01..06 / ET-01..05** | [測試通過] | 6 支目標重構測試套件 + `test_surface_bootstrap.py` 全數通過：`[PASS] core (passed=69, failed=0, errors=0, skipped=0, 15754.2ms)`。 | 2027-01-02 14:33 |
| **RT-02** | [測試通過] | `core` 預設軌道回歸 154/154 通過：`[PASS] core (passed=154, failed=0, errors=0, skipped=0, 31160.6ms)`（另本機 Windows `LongPathsEnabled=0` 致 `test_packaging_installer.py` 中 2 支未異動案例之沙盒暫存路徑逾 260 字元觸發宿主系統路徑限制；已以較短路徑獨立驗證 `ImmutableVenvPool.ensure_env` 正常通過，確認非本次重構回歸）。 | 2027-01-02 14:33 |
| **RT-03** | [測試通過] | `dev build core` 產出 `core@2.0.1.0.build`（196 files）；`install core@build --force` 升級 `v2.0.1.0 -> v2.0.1.build` 並成功重啟 Daemon；`ast sync` 完成 `gen=166, symbols=18655, edges=120547`；`kdb docs check` 檢核 48 份託管文檔 `errors=0, warns=0`。 | 2027-01-02 14:31 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：Core foundation 與 filesystem 無損收斂及沙盒回歸驗收 [跳過/免測]（依母計畫 batch_blueprint.md §3 批次中繼停靠豁免授權跳過）
