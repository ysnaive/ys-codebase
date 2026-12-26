# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元測試（新增） | 獨立子行程驗證 5 處新 PEP 562 門面（`foundation`/`installer`/`env`/`daemon`/`bootstrap`）零預載重型子模組、`__dir__` 完整與 `detect_caller_mode` 已自 `core.surface.cli` 移除 | FR-01, FR-04, EC-03 | `yscb/source/core/tests/test_core_architecture.py::TestCoreArchitecture.test_pep562_cold_lazy_isolation_and_cli_facade_cleanup` |
| **FT-02** | 整合測試（擴充） | 驗證 `QueryNodesInput.names` 精確符號名 SQL 下推、`SyncOutput.scanned_spaces` 回報已掃描空間 | FR-02, FR-03 | `yscb/source/ast/tests/test_l1_store_and_linker.py::TestTrack8BStoreAndSync.test_w17_union_space_clean_and_sync_owned_space_parity` |
| **FT-03** | 單元測試（新增） | 驗證 KDB Phase-1 `_batch_query_file_type_map` 傳遞去重 `names` 至 `AST_QUERY_NODES_REF`，且 `sync_docs_workspace` 僅對精確相符之 `ast_scanned_spaces` 略過重掃（不跨 union/owned 誤略過） | FR-02, FR-03, EC-02 | `yscb/source/knowledge-db/tests/test_governance_and_e2e.py::TestGovernanceUnit.test_phase1_names_pushdown_and_scanned_spaces_dedup` |
| **FT-04** | 單元測試（新增／清理） | 驗證 `run_plan_status` 子計畫改以 `├─`/`└─` 省略父目錄前綴且 `Active plan:` 保留完整路徑；移除 `_byte_patch.py` 孤立單測 | FR-04, FR-05 | `yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py::TestPlanEngineAndBacklog.test_plan_status_subplan_tree_format_omits_parent_prefix` |
| **FT-05** | 單元測試（修改） | 移除 `_case_matches_filter` 匯入並直接對 `match_filter_expr` 驗證過濾邏輯 | FR-04 | `yscb/source/dev/tests/test_testing_kit.py::TestFilterExpr.test_empty_single_term_and_match_filter_expr` |
| **ET-01** | 邊界測試（擴充） | 驗證 `QueryNodesInput.names` >500 與 `files` >500 笛卡爾分塊查詢不超 SQLite 999 參數上限且結果精確 | EC-01 | `yscb/source/ast/tests/test_l1_store_and_linker.py::TestTrack8BStoreAndSync.test_w17_union_space_clean_and_sync_owned_space_parity` |
| **ET-02** | 負向測試（擴充） | 驗證 `skip_scan=True` 及掃描拋出 `SPACE_NOT_FOUND` 時 `SyncOutput.scanned_spaces` 皆為空元組 `()` | EC-02 | `yscb/source/ast/tests/test_l1_store_and_linker.py::TestTrack8BStoreAndSync.test_sync_skip_scan_and_cooperative_cancel` |
| **ET-03** | 架構門禁（擴充） | 驗證全部 13 個 Core PEP 562 門面 `_LAZY_EXPORTS == __all__`、未知屬性必拋 `AttributeError` 且全模組執行期型別註解解析全通 | EC-03 | `yscb/source/core/tests/test_core_architecture.py::TestCoreArchitecture.test_core_cross_package_public_exports` |
| **ET-04** | 單元＋實機壓測（新增） | 驗證 `deployer.py` 於 `staging -> target` 遇短暫／持續 `PermissionError (EACCES)` 時依序退避重試與回退就地原子同步（含新裝、升級清舊檔、`finally` 容錯與真權限不足仍拋錯回滾），並於 `/workspace`（`virtiofs`）實機通過真唯讀 FD 雙鎖壓測 | NFR-01 | `yscb/source/core/tests/test_metadata_packaging.py::TestMetadataPackaging.test_deployer_staging_rename_lock_retry_and_inplace_fallback` + `/workspace` `install core@build --force --cold` |
| **RT-01** | 全軌道回歸 | `core`、`ast`、`knowledge-db`、`agents-workflow`、`dev` 五模組 `--all-scopes` 全軌道回歸、`dev check --all --strict` 與 `kdb docs check --strict` 及 `--help` 零重型匯入量測 | NFR-01 | `dev check --all --strict --cold`、`kdb docs check --strict --cold`、`dev test {core,ast,knowledge-db,agents-workflow,dev} --all-scopes --cold` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 / ET-03** | **Passed** | `core` 單測 `2/2 PASS`（6,430.5ms）；`dev test core --cold` `105/105 PASS`（20,076.3ms）；`-X importtime` 實測 `--help` 載入 `0` 個重型子模組，`01_launcher_help_cold` 降至 **219.09ms**（min 207.68ms，較先前 264.39ms 再省 ~45ms）；`status --cold` 中 `installer` 降至 0.097ms、`daemon` 降至 0.143ms。 | 2026-12-26 09:26 |
| **FT-02 / ET-01 / ET-02** | **Passed** | `ast` 靶向 `2/2 PASS`（11,611.1ms）覆蓋 `names` 單獨與 `files`+`names` 雙 >500 笛卡爾分塊、`scanned_spaces` 正向與 `skip_scan=True`/`SPACE_NOT_FOUND` 負向。 | 2026-12-26 09:23 |
| **FT-03** | **Passed** | Pre-UX 盲審抓出 union→owned 推斷在獨立 `target_key` 下可能漏掃，改為精確 `sp.space_id in ast_scanned_spaces` 並重跑 `dev test knowledge-db --all-scopes --cold` **15/15 PASS**（15,831.8ms）。 | 2026-12-26 09:22 |
| **FT-04** | **Passed** | `dev test agents-workflow --all-scopes --cold` **47/47 PASS**（64,516.3ms），含 `test_plan_status_subplan_tree_format_omits_parent_prefix` 與 `_byte_patch.py` 清理驗證。 | 2026-12-26 09:21 |
| **FT-05** | **Passed** | `dev test dev --all-scopes --cold` **79/79 PASS**（54,302.1ms），含 `test_empty_single_term_and_match_filter_expr`。 | 2026-12-26 09:21 |
| **ET-04** | **Passed** | `/workspace/ys-codebase` 實機靶向 `12/12 PASS`（29,134.8ms）；`core@build` 直接於 `/workspace` 連續 2 次自置換成功；實機 `virtiofs` 雙鎖壓測（A：`.staging_*` 內持有真唯讀 FD 跨 `os.replace`；B：持有 `yscb/.modules/core/manifest.json` 真唯讀 FD 下執行 `install core@build --force --cold`）皆 `rc=0` 通過且 `yscb/.modules/` 零殘留。 | 2026-12-26 09:40 |
| **RT-01** | **Passed** | 全倉實機全綠：`dev check --all --strict --cold` **7/7 PASS**（253 檔，0 fails/0 warns）；`/workspace` `kdb docs check --strict --cold` **25/25 PASS**（gen=454，0 errors/0 warns）；五模組 `--all-scopes` 合計 **363/363 PASS**（`core` **165/165** 84,764.6ms、`dev` 79、`ast` 57、`agents-workflow` 47、`knowledge-db` 15，0 failed / 0 errors / 0 skipped）。 | 2026-12-26 09:47 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

> **強制二元標定**：嚴禁未獲開發者確認即代為勾選！獲開發者明確拍板後，始可勾選 `- [x]` 並於同行明確標註 `[測試通過]`（實機驗收無誤）或 `[跳過/免測]`（開發者明示免測）。

- [x] **UX-01** [測試通過]：實機檢視 `python yscb.py aw plan status` 子計畫樹狀縮排輸出（省略父目錄前綴、`├─`/`└─` 與 `*` 對齊、`Active plan:` 保留完整相對路徑），並確認 `DR-01`～`DR-04` 與 `deployer.py` `virtiofs` 自置換根因修復成果符合預期（2026-12-26 開發者拍板通過並指示結案）
