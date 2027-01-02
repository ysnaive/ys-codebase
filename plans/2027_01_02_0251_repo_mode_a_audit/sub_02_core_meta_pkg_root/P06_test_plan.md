# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2027-01-02  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增／遷移） | 驗證 `ConfigStore` 保留 ID 攔截、`patternProperties`／遞迴機密脫敏、混合扁平／巢狀組態優先序、`SchemaExporter` VO 驗證、`inspect_module_layers` 剔除本機機密、`detect_installed_module_drift` 四態漂移、`surface_registry` 弱引用註冊與 `SnapshotVault` 過期／防竄改／unlink 回滾／`.tmp_prev_config_*` 保護（Windows 短路徑修復）。 | FR-01, FR-02, FR-05 | `test_metadata_config.py::TestMetadataConfig.{test_config_store_schema_fail_closed_redaction_and_dotted_keys,test_manifest_parser_layers_drift_probe_and_surface_registry,test_snapshot_vault_expiry_tamper_unlink_rollback_and_sole_prev}` |
| **FT-02** | 單元測試（新增／遷移） | 驗證 `ContributesAggregator` 之 `Optional`+`UNIQUE`、`None`-first Union、`uri_schemes` 部分覆寫與點號綁定、`locales` 驗證與 `@donor:` 注入免疫、ReDoS 區間集 AST 分析器、`uniqueItems` 數值正規化、循環／懸空 `$ref` Fail-Closed、`readonly` 閉包保護、`health_checks` 與 `extract_validated_health_checks` 型別與跨模組守門、`gated_allow_rules` 非法正則攔截，以及 `surface_helpers` 輔助 API。 | FR-01, FR-02, FR-05 | `test_metadata_contributes.py::TestMetadataContributes.{test_contributes_optional_unique_union_uri_override_and_locales,test_contributes_redos_unique_items_cyclic_refs_and_readonly_closure,test_contributes_health_checks_gated_rules_and_surface_helpers}` |
| **FT-03** | 單元測試（新增／遷移） | 驗證 `core.packaging.env` 之 `env_compute_spec_from_deps` PEP 503 `extras` 合併、`get_site_packages_dirs`、共享租約與跨群組同雜湊隔離保護、`touch_env_last_used` 節流、活躍目錄租約阻擋損毀環境刪除（Windows 短路徑修復）、`EnvHealthProbe.check_deep` 非法模組名與逾時清殺，以及 `env_repair_under_lock` 升格失敗還原 `evict_dir`。 | FR-03, FR-05, EC-01 | `test_packaging_env.py::TestPackagingEnv.{test_env_leases_gc_isolation_site_packages_and_extras,test_env_probe_timeout_and_repair_rollback_negatives}` |
| **FT-04** | 單元／靜態稽核（新增） | 驗證 `test_core_architecture` 禁止非 PEP 562 門面定義模組級 `__getattr__`；驗證 `yscb.py` URL `userinfo` 攔截、`HTTPError` Socket 零 `ResourceWarning` 關閉、通用 `--host-dir` 旗標解耦、`--sha256` 前置校驗；驗證 `scripts/bootstrap_cabin.py` 非零 `rc` 原子回滾原有／清理全新 `yscb.config.json`；驗證 `scripts/ci_release_pipeline.py` 預發行版號序、`~=`/`^=`/`2.0.*` 約束、不可變欄位防竄改、依賴級聯暫緩與原子 JSON 落盤。 | FR-01, FR-04, FR-05, EC-01 | `test_core_architecture.py::TestCoreArchitecture.test_core_cross_package_public_exports`、`test_launcher_audit.py::TestLauncherAudit.{test_launcher_and_bootstrap_py311_fstring_compat,test_launcher_http_security_socket_close_and_flag_decoupling,test_bootstrap_cabin_rolls_back_host_config_on_early_nonzero_rc,test_ci_release_pipeline_semver_constraints_detect_and_cascade_hold}` |
| **ET-01** | 邊界／負向測試（新增／純化） | 驗證 `core.packaging.installer` 之 FIFO 與 `ZIP_STORED` 大小異常攔截、HTTP 重導超 5 跳與重導內嵌憑證攔截、`_MAX_SOLVER_STEPS` 與 `_MAX_RECONCILE_ROUNDS` 超限報 `DEPENDENCY_CONFLICT`；驗證 `yscb.py` 非人類環境 `init --fix` 阻斷（`rc=4`）、`self-update` 缺 `main()` AST 拒絕、`auto_restore_on_drift` 保持 `--json` `stdout` 純淨，以及 `BOOTSTRAP_PROTOCOL_VERSION` 不符拒絕（`rc=2`）。 | FR-03, FR-04, FR-05, EC-01 | `test_packaging_installer.py::TestPackagingInstaller.{test_installer_solver_limits_http_redirect_guards_and_zip_anomalies,test_sidecar_tx_http_sha_mirror_heal_and_build_sync,test_tx_local_fallback_when_snapshot_restore_fails}`、`test_surface_cli_e2e_launcher.py::TestSurfaceCliE2ELauncher.test_launcher_negative_gates_and_auto_restore_json_purity` |
| **RT-01** | 全倉靜態與契約守門 | 驗證全倉 9 個第一方模組與 `workspace-launcher` 嚴格靜態稽核、契約編譯、AST 索引同步與託管文檔 `D1`–`D4` 一致性（0 錯誤 0 警告）。 | NFR-01 | `python yscb.py dev check --all --strict`、`python yscb.py dev build core`、`python yscb.py install core@build --force`、`python yscb.py ast sync`、`python yscb.py kdb docs check` |
| **RT-02** | `core` 預設全量與 E2E 回歸 | 驗證 `core` 預設軌道全部 16 支測試檔（167 項）100% 綠燈無 Windows `MAX_PATH` 失敗，並驗證啟動器與安裝器 `--all-scopes` E2E 套件全數通過。 | NFR-01, FR-05 | `python yscb.py dev test core -j 2`、`python yscb.py dev test core -k "test_surface_cli_e2e_launcher" --all-scopes -j 2`、`python yscb.py dev test core -k "test_packaging_installer" --all-scopes -j 2` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **RT-01** | [測試通過] | `dev check --all --strict` 全數 10/10 目標通過（`core`: files=191, contract=ok, fails=0, warns=0；`workspace-launcher`: files=2, fails=0, warns=0）；`dev build core` 產出 `core@2.0.1.0.build`（198 files）並完成 `install core@build --force`；`ast sync` gen=256（18,759 symbols, 120,639 edges）；`kdb docs check` 已檢核託管文檔=48, errors=0, warns=0。 | 2027-01-02 15:34 |
| **RT-02 (預設全量)** | [測試通過] | `python yscb.py dev test core -j 2`（於熱部署最新 `core@build` 後實測）：`[PASS] core (passed=167, failed=0, errors=0, skipped=0, 62313.6ms)`，涵蓋全部 **FT-01**～**FT-04** 與 **ET-01** 單元案例。 | 2027-01-02 15:35 |
| **RT-02 (Launcher E2E)** | [測試通過] | `python yscb.py dev test core -k "test_surface_cli_e2e_launcher" --all-scopes -j 2`：`[PASS] core (passed=2, failed=0, errors=0, skipped=0, 138147.4ms)`（涵蓋完整生命週期與 **ET-01** 負向閘門／`--json` 自癒純淨度）。 | 2027-01-02 15:26 |
| **RT-02 (Installer E2E)** | [測試通過] | `python yscb.py dev test core -k "test_packaging_installer" --all-scopes -j 2`：`[PASS] core (passed=17, failed=0, errors=0, skipped=0, 40039.5ms)`（涵蓋所有 `@e2e_test`、Windows `MAX_PATH` 修復與 **ET-01** 負向案例）。 | 2027-01-02 15:33 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：實機檢視 `core.metadata`、`core.packaging`、`yscb.py` 與 `scripts/*` 重構後行為與雙層文檔一致性 [跳過/免測]（依母計畫 batch_blueprint.md §3 批次中繼停靠豁免授權跳過）
