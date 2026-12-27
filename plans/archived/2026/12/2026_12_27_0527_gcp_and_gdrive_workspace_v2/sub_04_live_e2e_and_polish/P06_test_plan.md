# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增） | `GcpTransport` 三路徑（JSON PATCH / multipart / resumable）遞迴解凍凍結 `MappingProxyType` 載荷不拋 `TypeError` | REV-01 | `yscb/source/gcp-support/tests/test_transport_and_cli.py::test_transport_serializes_frozen_mappingproxy_payloads` |
| **FT-02** | 單元測試（新增） | 自訂 `repo_dir`/`default_branch` 雲端純分支平鋪拓撲、自由區隔離與 `encode_base_branch_dir`／保留名校驗 | REV-02 / REV-03 | `yscb/source/gdrive-workspace/tests/test_remote_state_and_reconciler.py::test_repo_layer_custom_default_branch_and_free_zone_isolation`；`test_classifier_git_and_state.py::test_scenario_k_nfc_normalization_case_collision_and_windows_reserved` |
| **FT-03** | 單元測試（新增） | 雲端 `<root>/.trash/` 預建與統一 `<root>/README.md` 受託管區塊冪等合併（保留自訂筆記、`repo/` 零雜物） | REV-02 / REV-03 | `yscb/source/gdrive-workspace/tests/test_watcher_and_cli.py::test_remote_scaffold_readme_merge_and_precreated_quarantine` |
| **FT-04** | 單元測試（新增） | 零預設 `/gdws_sync` Fail-Safe（空空間 0 推 0 拉）、`module.source://` 單向推流與拉回 `skipped_protected`、`SPACE_UPDATED_EVENT` 映射與移除 `gdws` 別名 | REV-04 | `yscb/source/gdrive-workspace/tests/test_watcher_and_cli.py::test_zero_default_space_boundary_readonly_module_source_and_no_gdws_alias` |
| **FT-05** | 單元測試（新增／修改） | `GIT_BATCH_MAX_PATHS = 2000` 批次切分、`GDWS_SYNC_REF` (`gdrive-workspace.sync` / `SyncInput`) 與 CLI (`gdrive-workspace.sync_cli`) 雙任務分離、`clean --dry-run` 零副作用預覽與實清 | REV-05 | `yscb/source/gdrive-workspace/tests/test_classifier_git_and_state.py::test_scenario_g_batched_git_routing_and_large_file_warnings`；`test_watcher_and_cli.py::test_sdk_sync_ref_contract_separation_and_clean_dry_run_preview` |
| **ET-01** | 邊界／異常測試（新增） | 單路徑遠端剪枝＋`ProgressEvent`、Shared Drive `list_changes` 無 `corpora`、批次 OR 列舉、託管夾搬移至 `.trash/` 偵測與非 404 錯誤重拋、`.trash/` 嚴格時間戳／RFC 3339 保留守門 | REV-04 / REV-05 | `yscb/source/gdrive-workspace/tests/test_watcher_and_cli.py::test_path_scoped_remote_scan_pruning_progress_events_and_prof_zero_overhead`, `test_shared_drive_changes_batch_list_watcher_moves_and_clean_timestamp_safety`, `test_watcher_managed_folder_move_survives_invalidation_and_transient_error_reraises` |
| **ET-02** | 邊界／異常測試（新增） | Overlay 墓碑生命週期與等價蒸發取消墓碑、`.gitignore` 保護、無異動狀態短路、狀態檔 SHA 快取、`--prefer remote` 墓碑解鎖、Step 0 刪除清理、重複夾／同名檔夾碰撞阻斷、非法名／冒號防崩潰、本機目錄拓撲快取與分類器萬用字元 | REV-03 / REV-04 / REV-05 | `yscb/source/gdrive-workspace/tests/test_remote_state_and_reconciler.py::test_overlay_tombstone_lifecycle_and_gitignore_symmetric_protection`, `test_noop_state_short_circuit_dry_run_prefer_and_pull_preserves_pending`, `test_state_sha_cache_prefer_remote_tombstone_cancel_and_step0_pending_delete`, `test_duplicate_folder_descendant_block_illegal_names_dot_filter_and_status_parity`, `test_sibling_file_folder_collision_dry_run_tombstone_offline_status_and_folder_cache`；`test_classifier_git_and_state.py::test_classifier_wildcard_glob_fallback_and_suffix_fast_path` |
| **RT-01** | 靜態合規全檢 | 全倉 10 模組 Manifest v2、SDK 邊界、Contributes 與禁用 API 嚴格檢查 | REV-01 ~ REV-05 | `python yscb.py dev check --all --strict` |
| **RT-02** | 子系統回歸 | `gcp-support` 全軌道沙盒回歸（含 `-W error::ResourceWarning`） | REV-01 | `python yscb.py dev test gcp-support --all-scopes -j 2` |
| **RT-03** | 子系統回歸 | `gdrive-workspace` 全軌道沙盒回歸（含 Scenarios A–K 與全部新增案例，`-W error::ResourceWarning`） | REV-02 ~ REV-05 | `python yscb.py dev test gdrive-workspace --all-scopes -j 2` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

- **Pre-UX 冷眼審查結論**：`REVIEW_STATUS: PASSED`（已完成三輪獨立 `no-ast-kdb` 盲審＋反方複審與 `[REV-05]` 靜態三類硬契約檢核；`tests/` 1:1 歸戶無碎片檔、無空殼斷言、無歷史墓碑、無工單註解殘留、`git status` 零沙盒污染）。

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **RT-01** | Passed | `[PASS] agents-workflow (files=30, contract=ok, fails=0, warns=0)` ... `[PASS] gcp-support (files=10, contract=ok, fails=0, warns=0)` / `[PASS] gdrive-workspace (files=19, contract=ok, fails=0, warns=0)` ...（10/10 模組全過，0 fails / 0 warns） | 2026-12-27 13:01 |
| **RT-02** (`FT-01`) | Passed | `[PASS] gcp-support (passed=10, failed=0, errors=0, skipped=0, 2106.8ms)`（log: `cache://dev/test-logs/gcp-support_latest.log`） | 2026-12-27 13:01 |
| **RT-03** (`FT-02`~`FT-05`, `ET-01`~`ET-02`) | Passed | `[PASS] gdrive-workspace (passed=26, failed=0, errors=0, skipped=0, 6280.6ms)`（log: `cache://dev/test-logs/gdrive-workspace_latest.log`） | 2026-12-27 13:01 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

> **強制二元標定**：嚴禁未獲開發者確認即代為勾選！獲開發者明確拍板後，始可勾選 `- [x]` 並於同行明確標註 `[測試通過]`（實機驗收無誤）或 `[跳過/免測]`（開發者明示免測，或引用母計畫預先批次授權條款）。

- [x] **UX-01**：實機確認 `yscb gdrive-workspace status`、`yscb gdrive-workspace sync --dry-run`（含進度回報與單路徑剪枝）、`yscb gdrive-workspace clean --days 0 --dry-run` 及 6 階段 Google Drive E2E 同步（`[REV-04]` 已實機完成推送 611 檔與衝突／隔離／清理閉環） `[測試通過]`
