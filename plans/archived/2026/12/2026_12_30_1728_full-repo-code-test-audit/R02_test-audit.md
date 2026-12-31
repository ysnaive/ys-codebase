# 專題調研與分析報告 (Research Report)

> **調研主題**：全倉測試套件深度審計（`test-audit`，Mode A）  
> **建立日期**：2026-12-30  
> **狀態帳本**：[plan.md](./plan.md)  

> **三步實質章節紀律**：本報告三節 1:1 對應 `aw.research-frame`（`§1` 問題界定）→ `aw.research-analyze`（`§2` 廣域盤點、深度實證剖析與反向反詰）→ `aw.research-conclude`（`§3` 結論收斂與拍板）；`§2` 採完全自由格式排版，依主題性質客觀呈現實證與分析，嚴禁硬湊無意義陪跑方案。

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：與 [R01_code-audit.md](./R01_code-audit.md) 同步執行，針對全倉 9 大第一方模組之測試套件（共 **64 支測試檔／~67.2k LOC**）進行 100% 唯讀 `T-01`–`T-06` 異味排查、1:1 子系統歸位映射與**跨版本／跨平台測試可靠性**盤點，確認所有 `T-03` 清理絕不造成唯一 `T-06` 覆蓋流失，作為後續修復閉環之測試安全網淨化藍圖。
- **調研範疇與約束條件**：
  - **涵蓋範圍**：`yscb/source/{core,dev,ast,knowledge-db,agents-workflow,agents-workflow-coding,gdrive-workspace,vscode-support,gcp-support}/tests/` 全部 64 支測試與夾具檔。
  - **模式與紀律**：**`Mode A`**（允許徹底整併、拆解巨石測試與刪除零覆蓋流失之墓碑）；全程零修改／零刪檔；所有 `T-03` 刪除建議皆經獨立反證器 `verifier` 執行活符號與 `T-06` 反向覆蓋查核；考量 `dev test -j 2` 採**檔案粒度**並行排程（`dev/testing/worker.py:330-355`），刻意區分「`virtiofs -j 2` 並行分片（保留）」與「真正巨石／波次碎片（`T-02`）」。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 全倉測試健康總覽與跨倉系統性測試異味（`S-7`）

| 模組 | 測試檔數 / LOC | 核准測試 `P0` | `T-03` 淨刪項（0 覆蓋流失） | 核心測試健康紅區 |
| :--- | :---: | :---: | :--- | :--- |
| `core/tests` | 27 檔 / 46.4kL | **13** | `_harness.py` 341L 死字串、`test_core_architecture.py` 310L 合成引擎與 `detect_caller_mode`、`test_surface_sdk.py` 墓碑、`test_cli_progress.py` 併檔後刪 | `_e2e_fixture.py` 先殺孤兒再斷言（永久假綠）；CLI E2E 零孤兒收割；`encode_typed` 污染 descriptor；3 支私有巨石套件（18.8kL）；`core.doctor` / drift / `FastHotCliSession` 零覆蓋 |
| `ast/tests` | 7 檔 / 5.1kL | **4** | `query_cache_size` 探針（同檔 L172 已覆蓋） | 4 處 `if isinstance` 漏 `assertIsInstance` 假綠；外部 donor 未實跑 `L0Service`；`test_l1_store_and_linker.py` 2,782L 雜燴檔；活躍 WAL 連線期直呼 `sqlite3.connect` |
| `gdrive-workspace/tests` | 5 檔 / 2.0kL | **3** | `test_watcher_and_cli.py:142` `aliases == ()` 墓碑 | `_counting_git` 3 參 vs 2 參錯配；`sys.modules` + `importlib.reload(vscode_dtos)` 污染；`_fake_drive.py` 缺 `list_children_batch()` 逼出 `isinstance` 生產繞道 |
| `dev/tests` | 9 檔 / 4.0kL | **2** | `test_progress.py` 併檔後刪、`test_release.py:998-999` `dev release` 3 行墓碑 | `test_checker.py` 直讀真實倉庫並 grep 靜態 `SKILL.md`（`T-04`）；`test_testing_kit.py` 順序相依與吞 `os.symlink` 錯誤（`T-01`）；5 處 `@build --approve=` 退避掩蓋白名單退化 |
| `gcp-support/tests` | 3 檔 / 0.7kL | **2** | 0 項 | 測試名含 `_validates_state_` 卻 0 測 CSRF 400/error/timeout/cancel；完全缺 HTTP 401 換票重試（漏放 `sdk.py:382` P0） |
| `knowledge-db/tests` | 3 檔 / 1.8kL | **1** | 6 條退役 v1 墓碑斷言（保留 v4 migration 與 `frontmatter_kind="other"`） | `_ProbeMod.on_init` 開 DB 漏 `on_close()`；10 處重複 `ModuleType` `sys.modules` 污染；3 處無條件匯入選配 `agents-workflow`；`racy-clean` 依賴真實 `time.time_ns` |
| `agents-workflow` + `awc/tests` | 6 檔 / 6.5kL | **1** | 0 項（全數對應活符號） | `awc/tests` 2 處永久注入 `_awc_gate_unit_pkg` 至 `sys.modules`；共享沙盒無 `ISOLATED_SANDBOX` 寫檔；`importlib.reload(vscode_dtos)` 污染；缺圍欄簽核繞過與繁中失敗詞回歸 |
| `vscode-support/tests` | 4 檔 / 0.8kL | **0** | 0 項 | 0 項 P0；僅純邏輯測試誤掛 `WorkspaceTestFixture`、重複 `_Fake*` stub 與 validator/JSONC 邊界 `T-06` 補齊 |
| **合計** | **64 檔 / 67.2kL** | **26** | **全部核驗 0 條 `T-06` 覆蓋損失** | 六大跨倉系統性異味：`sys.modules` 永久注入（12 處）、`importlib.reload` 分裂、`os.symlink` 吞錯假綠、孤兒先殺後驗／零收割、殘缺替身逼出生產 `isinstance`、純邏輯測試誤掛重型夾具 |

### 2.2 `core/tests` 1:1 歸位藍圖與 `P0` 明細（27 檔／46.4kL；核准 13 P0）

- **1:1 檔案整併與分片保留策略**：
  - **保留 `-j 2` 檔案分片（非 `T-02`）**：`test_rc_e2e_{a,b}.py`、`test_runtime_daemon_{a,b}.py`、`test_surface_cli_e2e_{bootstrap,core_a,core_b,launcher,lifecycle,obs}.py` 維持檔案並行粒度，將 3 支私有巨石套件（`_cli_e2e_suite.py` 11.7kL、`_runtime_daemon_suite.py` 5.6kL、`_rc_e2e_suite.py` 1.4kL；核實 0 死函式）解構為各檔獨立 `@e2e_test` 方法，並將混雜其中之 Logical 單元測試（`test_runtime_daemon_a.py:81-121`、`core_b.py:43-250`、`launcher.py:17-127`）遷回單元測試套件。
  - **單元／基礎設施 1:1 拆分**：`_harness.py` (2,385L) → `_unit_helpers.py`（零 `execution`/`_boot` 依賴）+ `_e2e_harness.py`（刪 341L 死字串）；`test_foundation_fs.py` (3,178L) → `test_foundation.py` + `test_fs.py` + `test_execution_core.py`；`test_vfs_storage_space.py` (4,899L) → `test_vfs.py` + `test_storage.py` + `test_space.py`；`test_metadata_packaging.py` (7,419L) → `test_metadata_config.py` + `test_metadata_contributes.py` + `test_packaging_env.py` + `test_packaging_installer.py`；`test_surface_sdk.py` (4,189L) → `test_surface_sdk.py` + `test_surface_cli.py` + `test_surface_bootstrap.py`；`test_cli_progress.py` (580L) 併入 `test_surface_cli.py` / `test_surface_bootstrap.py` 後刪除；`test_unplug.py`、`_paths.py`、`__init__.py` 標記 Keep/Pass。
- **核准 13 項 `P0`**：
  1. `_e2e_fixture.py:18,37-42` + `test_runtime_daemon_{a,b}.py:17`（`T-01`/`T-05`）：`_reap_before_assert_orphans = True` 先 SIGKILL 孤兒再斷言零孤兒，使兩套 Daemon E2E 孤兒洩漏偵測永遠假綠。
  2. `test_surface_cli_e2e_*.py`（6 檔，`T-05`）：全繼承裸 `LogicalTestFixture` 零孤兒收割，且 `bootstrap`/`obs` 自建 `TemporaryDirectory`、`_cli_e2e_suite.py:8212,8356` 將 `daemon start -d` 置於 `try:` 外。
  3. `_rc_e2e_suite.py:552-575`（`T-05`/Cross-Plat）：`pty.openpty()` 置 `try:` 外恐洩漏 fd，且 `os.read(master_fd, 256)` 缺 `select.select` 逾時與 Linux `errno.EIO` 處理。
  4. `_rc_e2e_suite.py:1014-1030`（`T-01`）：`cold_1` 僅 `sleep(0.05)` 即送熱 RPC 且未斷言 `cold_1` 先取鎖，無競爭下靜默通過。
  5. `test_surface_sdk.py:3247-3259`（Bug/`T-05`）：`finally` 還原 `_DC.encode_typed = orig_enc` 漏包 `staticmethod(...)`，永久破壞同行程 descriptor 語意。
  6. `_harness.py:18-35,1789-2129`（`T-02`/`T-03`/`T-04`）：頂層強制匯入 `core.execution.{rpc,runtime}` 與 `_boot` 污染底層單元測試；4 組常數（341L）全倉 611 檔 0 引用。
  7. `test_core_architecture.py:1228-1538,1694-1727,2010-2011`（`T-03`）：310L Markdown Living Spec 引擎僅對 `"synthetic.md"` 自測（0 實檔呼叫）與 `detect_caller_mode` 墓碑；另 `L767-774` `_CLI_LAZY_IMPORT_ALLOWLIST` 殘留 3 條過時條目。
  8. `test_metadata_packaging.py:710-724,1491-1500,2841-2850`（`T-01`）：吞 `os.symlink` `OSError` 後照跑空洞斷言；mid-flight cancel 設 `else:` 靜默放行。
  9. 四大跨領域單體拆分與逆向匯入清零（4 項合併追蹤）：`test_foundation_fs.py`、`test_vfs_storage_space.py`、`test_metadata_packaging.py`、`test_surface_sdk.py` 拆檔並清除底層逆向匯入 `WorkspaceKernel`/`_LazySdkWorkspaceContext`/`_annotate_transport_lost_outcome`。
  10. `T-06` 關鍵覆蓋缺口：`core.doctor`（0 次真實 E2E）、`_detect_module_drift_fast`/`_maybe_emit_module_drift_notice`（0 次呼叫）、`FastHotCliSession`/`wrap_fast_hot_cli_factory`（0 單元測試）、`test_surface_cli_e2e_launcher.py` 5 案全 mock `_delegate_to_microkernel` 且硬編 `parents[4]`、`foundation/health.py` 缺獨立單元負向測試、`test_launcher_audit.py` 缺協定版本與全域旗標同步斷言。
- **與 `R01` 重構耦合提醒**：`_cli_e2e_suite.py:1558,7421,10213` 與 `_runtime_daemon_suite.py:4951,5179` 直接 monkey-patch `system_pkg_ops`/`space_sync`/`WorkspaceKernel.__init__`/`_ActiveWorkerHandle`，應於收斂期改走 DI Port。

### 2.3 其餘 8 模組測試套件 `1:1` 映射與 `P0`/`P1` 處方明細（37 檔／20.8kL；核准 13 P0）

| 模組 / 檔案 | 目標 1:1 映射 | Smell | 核准處方（含 `T-03`/`T-06` 驗證） |
| :--- | :--- | :---: | :--- |
| **`dev/tests`**（9 檔，2 P0） | `test_progress.py` (186L) 3 方法分流併入 4 子系統測試檔後刪除；`test_scaffold.py:99-155` 純 `core` 測試遷至 `core/tests/`；其餘 7 檔 Keep & Purify | `T-01`–`T-06` | **P0**：① `test_checker.py:790-804` 直讀真實倉庫並 grep 靜態 `SKILL.md`（`T-04`）；② `test_testing_kit.py:326-374` 順序相依假綠＋吞 `os.symlink` 錯且 Windows 分支漏斷言 `ok`（`T-01`）。**P1**：拔除 4 檔 5 處 `@build --approve=` 退避；`_PKG_DISTS_CACHE` 加 `try...finally`；刪 `test_release.py:998-999` 3 行 `dev release` 墓碑；補 `bump --dry-run --sync-launcher`/`change add`/`index-patch`/worker 崩潰 `T-06`。 |
| **`ast/tests`**（7 檔，4 P0） | `test_l1_store_and_linker.py` (2,782L) 拆為 `test_l1_linker.py` + `test_l1_store_and_sync.py`，錯置之 L0/query/grep 歸位；其餘 6 檔 Keep & Fix | `T-01`, `T-02`, `T-05`, `T-06` | **P0**：① `test_l0_treesitter_and_regions.py:67,69,134,136` 4 處 `if isinstance` 漏 `assertIsInstance`；② `test_e2e_scenarios_and_extensions.py:112-265` 外部 donor 未實跑 `L0Service` 且含死欄位 `container_node_types`；③ `test_l1_store_and_linker.py` 54% 巨型雜燴檔（11 個波次名 + 11× 建表 + 27 fakes）；④ `L1823,1849,1867,1886` 活躍連線直開 WAL DB（`virtiofs` `SIGBUS`）。刪 `query_cache_size` 探針 0 流失；補 `is_pure_non_code_delta >= 500`、並發逐出、跨空間 `grep` `T-06`。 |
| **`knowledge-db/tests`**（3 檔，1 P0） | `test_lexical_and_lexicon.py` → `test_lexicon.py`（改 `LogicalTestFixture`）；`test_governance_and_e2e.py` (1,512L) 拆為 `test_governance_unit.py` + `test_kdb_e2e.py`；`test_store_and_sync.py` Keep & Fix | `T-01`–`T-06` | **P0**：`test_store_and_sync.py:39-47` `_ProbeMod.on_init` 開 DB 漏 `on_close()`。**P1**：`racy-clean` 改 mock `time.time_ns`（反證自 P0 降 P1）；清 10 處重複 `ModuleType` `sys.modules` 污染與 3 處無條件匯入選配 `agents-workflow`；刪 6 條退役 v1 墓碑（零 `T-06` 流失，同步更新 `kdb.md` §2），**保留** `TestSchemaV4PurgeMigration` 與 `frontmatter_kind="other"`；補 `gfm`/`bg_sync`/聯集 `/docs`/D4 雙錯 `T-06`。 |
| **`agents-workflow` + `awc/tests`**（6 檔，1 P0） | 保留現有 6 檔 1:1 結構；將 4 支純記憶體測試自 `WorkspaceTestFixture` 遷回 `LogicalTestFixture` | `T-02`, `T-05`, `T-06` | **P0**：`awc/tests/test_aw_coding_gates_and_e2e.py:946-955,1026-1035` 永久注入 `_awc_gate_unit_pkg` 至 `sys.modules`（改直接 `from agents_workflow_coding import doc_checkers, gates`）。**P1**：`test_foundation_and_markdown.py:611-788` 補 `ISOLATED_SANDBOX` 並修 `L1172`/`L1184` 同類重複 `def read_bytes`；`test_plan_engine_and_backlog.py:539` 消除 `importlib.reload(vscode_dtos)` 分裂；0 項 `T-03` 刪除；補 `INVALID_CARRIER`/split `P04`/圍欄簽核繞過與繁中失敗詞回歸 `T-06`。 |
| **`gdrive-workspace/tests`**（5 檔，3 P0） | `test_remote_state_and_reconciler.py` → `test_remote_state.py` + `test_reconciler.py`；`test_watcher_and_cli.py` → `test_watcher.py` + `test_drive_client.py` + `test_module_entry_cli.py` + `test_vscode_providers.py`；`_fake_drive.py` + `test_classifier_git_and_state.py` Keep & Purify | `T-01`–`T-06` | **P0**：① `test_remote_state_and_reconciler.py:617-626` `_counting_git` 3 參 vs `_fake_drive.py:370` 2 參錯配；② `test_watcher_and_cli.py:577-592` `sys.modules` + `importlib.reload(vscode_dtos)` 污染；③ `_fake_drive.py:68-281` 缺 `list_children_batch()` 逼出 `reconciler.py:397,604` 生產 `isinstance` 繞道。刪 `L142` `aliases == ()` 墓碑與遷移 `classify_eligibility` 皆 0 流失；修 `L130` 恆真斷言；補 `DriveClient`/overlay 蒸發/大小寫安全遮罩 `T-06`。 |
| **`gcp-support/tests`**（3 檔，2 P0） | 保留 3 檔，可抽 `_test_helpers.py` 去重 `_provision_vfs` 與 stubs | `T-01`, `T-02`, `T-06` | **P0**：① `test_credentials_and_oauth.py:257-295` 測試名含 `_validates_state_` 卻從未測 CSRF 400/`error=`/timeout/cancel；② `test_transport_and_cli.py:128-295` 完全缺 HTTP 401 換票重試測試（直接漏過 `sdk.py:382` P0）。**P1**：`HTTPError` 補 `close()` 斷言；背景 `_worker` 例外回傳與改用 `urlsplit`/`parse_qs`；刪 8 筆未用匯入；補 308 續傳/LRO/revoke 負向 `T-06`。 |
| **`vscode-support/tests`**（4 檔，0 P0） | 保留 4 檔；`test_ext_synthesizer.py` 純記憶體案例遷回 `LogicalTestFixture` | `T-01`, `T-02`, `T-06` | **0 項 P0 / 0 項 `T-03` 刪除**；整合 3 套重複 `_Fake*` stub；補 `validate_contributes_and_bundle` 5 條失敗規則、`status_bar`/`diagnostics`、JSONC 單行/CRLF/orphan schema 裁剪 `T-06`。 |

### 2.4 `T-03` 刪除零覆蓋流失總覆核與跨版本測試加固原則

- **零 `T-06` 覆蓋損失總確認**：全倉核准刪除項皆已完成反向覆蓋對照（`core`: `_harness.py` 4 組死字串、`test_core_architecture.py` 310L 合成引擎與 `detect_caller_mode`、`test_surface_sdk.py` 墓碑、`test_cli_progress.py` 併檔刪除；`dev`: `test_progress.py` 併檔刪除、`dev release` 3 行墓碑；`ast`: `query_cache_size` 探針；`kdb`: 6 條 v1 墓碑；`gdws`: `aliases == ()` 單行墓碑）；`aw`/`awc`/`gcp`/`vscode` 均為 **0 項 `T-03` 刪除**。
- **跨版本與跨平台測試加固紅線**：
  1. 全面禁止 `try: os.symlink(...) except OSError: pass` 靜默放行，統一改標 `@requires(TestRequirement.SYMLINK)`。
  2. 全面拔除 `time.sleep(...)` 競態與硬壁鐘斷言（`<1.5ms`/`<1.0s`），改採事件同步、`wait_until`、`os.utime` 與可注入時鐘。
  3. 全面淘汰測試期 `ModuleType` 注入全域 `sys.modules` 與原地 `importlib.reload()`；所有子行程測試統一啟用 `encoding="utf-8", errors="replace"`、Windows `CREATE_NO_WINDOW` 與 `-W error::ResourceWarning`。
  4. 修復 `_e2e_fixture.py` 孤兒先殺後驗並推廣至全部 CLI E2E 套件。

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：全倉 64 支測試檔（67.2k LOC）已完成 100% 唯讀 `T-01`–`T-06` 審計與獨立反證，共核准 **26 項測試 `P0`**（涵蓋假綠孤兒偵測、靜默吞錯、跨行程全域 `sys.modules`/descriptor 污染、活躍 WAL 直連 SQLite、以及 `core.doctor`/HTTP 401/CSRF/圍欄簽核等關鍵 `T-06` 空白），且所有 `T-03` 清理項目均已證實 **0 條 `T-06` 覆蓋損失**。
- **後續建議**：與 [R01_code-audit.md](./R01_code-audit.md) 綁定同步執行——在每個修復子計畫中**先落地該模組之 `P0` 測試加固與 `T-06` 負向回歸用例**（確保每個生產 `P0` 修復都有真實紅→綠護欄），再依本報告 1:1 映射表執行巨石測試拆解與 `T-03` 淨化（維持 `dev test <mod> -j 2` 檔案並行粒度，嚴禁破壞既有有效覆蓋）。

- [x] 確認開發者對調研結論與後續方向之拍板（2026-12-30 核准並併入 `aw.batch` 同步淨化測試安全網與 1:1 拆解）
