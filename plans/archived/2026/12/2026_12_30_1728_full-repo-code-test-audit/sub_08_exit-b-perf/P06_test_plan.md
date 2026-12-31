# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-31  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合與單元測試（擴充） | 驗證 `core.space.{status,files,diff,scan}_batch` 與 `SpaceClient.{status_many,list_files_many,diff_many,scan_many}` 1:1 保序、空序列零 RPC 短路、`core.space.files_batch` typed fast path（`batch_enc_hits == 0`），以及 `ast`／`knowledge-db` 批次呼叫與部分空間 `SPACE_NOT_FOUND`/`ACCESS_DENIED` 降級 | REV-01 | `yscb/source/core/tests/test_surface_bootstrap.py::TestSurfaceBootstrap.test_union_config_visibility_and_scan`；`yscb/source/ast/tests/test_l1_store_and_sync.py`；`yscb/source/ast/tests/test_l1_queries_and_cli.py`；`yscb/source/knowledge-db/tests/test_store_and_sync.py`；`yscb/source/knowledge-db/tests/test_governance_unit.py` |
| **ET-01** | 安全與邊界測試（擴充） | 驗證 `SpaceClient.*_many` 拒絕非序列輸入（`ValueError`）、拒絕保留空間（`core/readonly`, `/readonly`）與私有跨模組空間（`mod_a/cfg_priv`），以及跨工作區呼叫 `core.space.scan_batch` / `core.space.files_batch` 強制 `ACCESS_DENIED` | REV-01 | `yscb/source/core/tests/test_surface_bootstrap.py::TestSurfaceBootstrap.test_union_config_visibility_and_scan` |
| **FT-02** | 並行與 TLS 單元測試（新增） | 以 `threading.Barrier(2)` 實證 `run_parallel_with_inherited_tls()` 與 `PackageTaskGroup.doctor()` Tier-1／Tier-0 真正並行重疊、TLS（`caller_module`/`call_tree_id`/`ProfilerSession`）精準承繼、`DoctorProbes` 子樹合併，且即使後序探針先完成仍保持 `(donor_id, check_key)` 與 `recommended_fixes` 確定性排序 | REV-02 | `yscb/source/core/tests/test_surface_bootstrap.py::TestSurfaceBootstrap.test_doctor_parallel_probes_deterministic_order_and_tls_propagation` |
| **RT-01** | 全倉靜態與全軌道雙平台回歸 | 驗證 `REV-01`–`REV-05` 跨 Linux 與 Windows（`--all-scopes` 全 5 軌道）零失敗、零 300s Worker 超時與零 Logical 30s 預算超時（涵蓋 `test_compiler_cache_and_frontmatter.py`、`test_releaser_and_locale.py`、`test_surface_cli_e2e_core_c.py` 拆分與 `@test_timeout(90_000)` 標註） | REV-01, REV-02, REV-03, REV-04, REV-05 | `python yscb.py dev check --all --strict`；Linux：`dev test {core,ast,knowledge-db,agents-workflow} -j 2`；Windows：`dev test --all --all-scopes --no-build` ＋ `dev test {agents-workflow,core} --all-scopes --no-build -j 2 --cold` |
| **RT-02** | 基準效能與健康狗食回歸 | 驗證 `DA-01` 與 `DA-02` 實測加速（`B7 doctor_cold`、`B4 kdb_docs_check`、`B3a ast_grep_warm`）與全倉 `kdb docs check --strict`／`doctor --cold` 健康通過 | REV-01, REV-02 | `perf_bench.py --warmup 1 --runs 5`；`python yscb.py kdb docs check --strict`；`python yscb.py doctor --cold` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

- **Pre-UX Fresh-Eyes 靜態覆核 (`REVIEW_STATUS: PASSED`)**：
  - 掃描 `git diff edfda093..HEAD -- yscb/source/`（29 檔）：零 `REV-XX`/`DA-XX`/`sub_08` 工單註解殘留、零 `type: ignore`、零新增 `FORBIDDEN_UNMANAGED_THREAD` 覆寫（執行緒池收斂於既定白名單 `core/execution/runtime/step_host.py`）、零放寬或刪除既有斷言、`dev check --all --strict` 10/10 PASS（0 fails / 0 warns）。

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | Passed | Linux：`[PASS] core (passed=144, failed=0, errors=0, skipped=0, 20438.7ms)`、`[PASS] ast (passed=65, failed=0, errors=0, skipped=0, 65969.0ms)`、`[PASS] knowledge-db (passed=25, failed=0, errors=0, skipped=0, 3434.2ms)` | 2026-12-31 04:58 |
| **ET-01** | Passed | Linux：`test_union_config_visibility_and_scan`（`batch_rpc_ok=True`, `batch_enc_hits=0`, `denied_batch_codes == ['access_denied'] * 4`, `x_scan_batch_code == x_files_batch_code == 'access_denied'`）全數通過 | 2026-12-31 04:58 |
| **FT-02** | Passed | Linux：`[PASS] core (passed=1, failed=0, errors=0, skipped=0, 2554.0ms)`（`test_doctor_parallel_probes_deterministic_order_and_tls_propagation` 含雙 `Barrier(2)` 與 `DoctorProbes` 子樹合併）並併入 `core` 144/144 全綠 | 2026-12-31 04:58 |
| **RT-01** | Passed | Linux：`dev check --all --strict` 10/10 PASS；`agents-workflow --all-scopes -j 2` 81/81 PASS（拆分後兩檔 26/26 PASS, 25.3s）；`core --e2e -k "core_b or core_c"` 6/6 PASS（32.6s）。Windows 全軌道（`--all-scopes --no-build -j 2 --cold`）：`[PASS] agents-workflow (passed=81, failed=0, errors=0, skipped=0, 468765.0ms)`、`[PASS] core (passed=200, failed=0, errors=0, skipped=4, 604625.0ms)`（4 筆預期無 symlink 權限 skip），併計其餘 7 模組全倉 Windows 合計 **571 PASS / 0 FAILED / 0 ERRORS** | 2026-12-31 06:19 |
| **RT-02** | Passed | `perf_bench.py --warmup 1 --runs 5`：`B7 doctor_cold` `1358.30 → 1053.61 ms`（-304.7ms，累計 vs Step 0 -32.4%）、`B4 kdb_docs_check` `217.00 → 199.25 ms`（-17.8ms）、`B3a ast_grep_warm` `236.47 → 206.12 ms`（-30.4ms）、`B6 dev_check_all` `294.33 ms`；`kdb docs check --strict` 48/48 PASS（0 errors / 0 warns） | 2026-12-31 06:19 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：開發者已於 Windows 實機跑通全倉 9 模組全軌道測試（`agents-workflow` 81/81、`core` 200/200、全倉 571 PASS / 0 FAILED），並依 [batch_blueprint.md](../batch_blueprint.md) §3 批次中繼授權與本輪顯式確認，推進至 `kdb.sync-docs` → `code.p07` 收官併入母計畫 `aw.batch-review` 總驗收 `[跳過/免測]`
