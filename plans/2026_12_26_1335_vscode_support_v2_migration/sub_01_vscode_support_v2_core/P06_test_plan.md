# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元／E2E 擴充 | 驗證 `DaemonStatusSnapshot` 新增 5 欄遙測（`daemon_rss_mb`, `total_in_flight_tasks`, `active_background_turns`, `queued_background_events`, `periodic_schedules`）與 `CONTROL_STATUS` 線格式及 `PeriodicTriggerLoop.snapshot_schedules()` | FR-01 | `yscb/source/core/tests/_runtime_daemon_suite.py` (`test_daemon_shell_and_controls`, `_verify_periodic_state_persistence_and_resilience`) |
| **FT-02** | 單元／隔離測試 | 驗證 `core.config.inspect` 頂層本機呼叫回傳脫敏 `project_layer`、無機密 `local_layer` 與排序 `configured_local_secrets`，且跨模組呼叫零洩漏 | FR-02 | `yscb/source/core/tests/test_surface_sdk.py::TestSurfaceSdk.test_config_inspect_dual_layer_provenance_and_isolation` 及 `_cli_e2e_suite.py` |
| **FT-03** | 單元／整合測試 | 驗證 `sdk.py` 4 擴充點編譯、ViewProtocol v1 DTO、`vscode status` CLI 別名、路線 A `package.json`（`"extensionKind": ["workspace"]`、`yscb-explorer` 3 內建視圖）、`uri_mounts` 與 `sync_local_extension=False`/`sync_pylance_stubs=False` 反向清理 | FR-03, FR-07, FR-08, NFR-04, NFR-05 | `yscb/source/vscode-support/tests/test_ext_synthesizer.py` (`test_sdk_extension_points_and_dto_construction`, `test_synthesized_extension_manifest_and_reverse_cleanup`) |
| **FT-04** | 整合測試 | 驗證 Regular Package `typings/yscb/__init__.py` 雙形態（`sdk.py` ↔ `sdk/`）鏡像與切換清理、單檔 Schema 物化與孤兒清理、JSONC 無損註解／逗號修補、二次 `sync` Zero-Touch（`mtime_ns` 不變）及 `revert` 完整還原 | FR-04, FR-05, FR-06, FR-08, NFR-03, NFR-05 | `yscb/source/vscode-support/tests/test_jsonc_and_projector.py` (`test_jsonc_preserves_comments_unmanaged_trailing_commas_and_strips_tail_comma_on_revert`, `test_sync_idempotency_sdk_bridge_and_revert`, `test_custom_stub_path_and_pyrightconfig_conflict_respected`) |
| **FT-05** | 雙閘門防漂移測試 | 驗證 `extension_src/src/*.ts` 與 `assets/extension/bundle_manifest.json` SHA-256 同步、`dist/extension.js < 200 KiB`（實測 42,935B）及 `.build` zip 排除 `extension_src/` 與 `node_modules/` | FR-03, FR-08, NFR-01, NFR-02 | `yscb/source/vscode-support/tests/test_bundle_sync.py::TestExtensionBundleSync.test_bundle_manifest_matches_ts_sources_and_size_cap` |
| **FT-06** | Node.js TS 單元測試 | 驗證 TS 四態機 RPC 握手、`CONTROL_STATUS`、Config GUI `--cold --json` `TaskOutcome` 解包與雙層渲染、`profiler_summary.by_task`/`trace_id` 合併、`core.*` CLI 前綴剝離、`buildSanitizedHumanPtyEnvDelta` 28 鍵 `null`-Overlay 與免 Shell 路由 | FR-09, FR-10, FR-11, FR-12, NFR-04 | `yscb/source/vscode-support/extension_src/test/extension.test.mjs` (`cd yscb/source/vscode-support/extension_src && npm test`) |
| **ET-01** | 邊界／異常測試 | 驗證損毀 JSONC 拋 `CONFIG_INVALID` 拒寫、非法／重複 `CONTRIB_ID_PATTERN` 3 處攔截、非自身移除不觸發 `revert`、無 `extension_src/` 封包 validator 自動略過、Windows `PermissionError` 3 次短退避重試 | EC-01, EC-02, EC-09, EC-10 | `test_jsonc_and_projector.py` (`test_jsonc_rejects_corrupt_or_non_object_inputs`, `test_permission_retry_and_self_removing_mapper`), `test_ext_synthesizer.py` (`test_contrib_identifier_and_duplicate_action_rejection`, `test_validator_rejects_bad_contrib_ids_and_skips_missing_extension_src`) |
| **ET-02** | Node.js TS 邊界測試 | 驗證異端 `daemon.json.workspace_root` 0 次 TCP 建連、`pythonExe` `ENOEXEC` 降級、`boot_id` 換代拒舊 epoch、休眠寫機密禁入 `argv` 改走無參喚醒 + TCP RPC 且日誌零回顯 `payload`/`auth_token`、分離式沙盒與 Symlink/黑名單攔截、`.jsonl` CJK 位元組截斷／超窗單行／輪替與 1,000 事件防雪崩 `<=4` 併發 | EC-03, EC-04, EC-05, EC-06, EC-07, EC-08, NFR-03 | `yscb/source/vscode-support/extension_src/test/extension.test.mjs` (全 7 項測試) |
| **RT-01** | 全倉靜態憲法與模組回歸 | 驗證全倉 7 模組 + 啟動器通過 `dev check --all --strict`、`core` 架構與遙測回歸全綠、`vscode-support --all-scopes` 全綠與 `core@build` 熱部署 | NFR-01, NFR-02, NFR-06 | `python yscb.py dev check --all --strict`、`python yscb.py dev test vscode-support --all-scopes --no-check -j 2`、`python yscb.py dev test core -k "test_config_inspect_dual_layer_provenance_and_isolation or test_core_kernel_ast_and_internal_dag or test_daemon_shell_and_controls" --all-scopes --no-check -j 2` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | `dev test core -k test_daemon_shell_and_controls --all-scopes -j 1`：`passed=1, failed=0, errors=0`；`PeriodicTriggerLoop.snapshot_schedules()` 實測通過（註：同檔末尾既有 symlink 斷言受限於容器 `virtiofs` 無 symlink 權限，屬既知環境限制 `TODO-42`）。 | 2026-12-26 14:03 |
| **FT-02** | Passed | `dev test core -k "test_config_inspect_dual_layer_provenance_and_isolation or test_core_kernel_ast_and_internal_dag" --no-check -j 2`：`[PASS] core (passed=2, failed=0, errors=0, skipped=0, 13103.1ms)`。 | 2026-12-26 14:06 |
| **FT-03 ~ FT-05 / ET-01** | Passed | `dev test vscode-support --all-scopes --no-check -j 2`：`[PASS] vscode-support (passed=14, failed=0, errors=0, skipped=0, 27571.4ms)`（含 Auto-Contract 5/5、JSONC/Bridge/Projector、Synthesizer/Validator、Bundle Sync）；`dev build vscode-support` 產出 31 檔 zip，零 `extension_src/` 或 `node_modules/` 殘留。 | 2026-12-26 14:06 |
| **FT-06 / ET-02** | Passed | `cd yscb/source/vscode-support/extension_src && npm run typecheck && npm run build && npm test`：`tsc --noEmit` 0 錯、`dist/extension.js=42935B`、Node.js `7/7 pass, 0 fail (480ms)`（已涵蓋 Pre-UX 盲審 5 項 Must Fix 回歸）。 | 2026-12-26 14:02 |
| **RT-01** | Passed | `dev check --all --strict`：`8/8 PASS`（`agents-workflow`, `agents-workflow-coding`, `ast`, `core`, `dev`, `knowledge-db`, `vscode-support`, `workspace-launcher` 皆 `fails=0, warns=0`）；`dev build core && install core@build --force` 熱部署成功。 | 2026-12-26 14:06 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：[跳過/免測] 開發者明示免測結案 `sub_01`，並將於後續 `sub_02+` 專案實機落地與下游模組適配階段執行完整實機驗收。
