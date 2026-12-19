# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Dev 2.0 宣告式變更集、唯讀版控與發布管線、Core R1-b / `yscb://` 邊界修正與 `dev.md` 升格 Active Living Spec (`sub_06_dev_release_and_active_spec`)  
> 建立日期：2026-12-19  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Passed  
> 模型：Gemini Neon (High)  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 單元 / 整合 | Core 2.0 14 協議矩陣、非保留 `yscb://<subdir>` 放行（維持攔截裸 `yscb://`、`.modules`/`.config.local`/`.storage.local`/`.venv`/`.cache`/`.snapshots`/`.mirror`/`.build`/`config`/`storage`/`source`/`yscb.config.json`/`.yscbignore`）及 R1-b 唯讀授權（授權 `dev` 可鎖 `module.source://` 含 `core`；未授權 `rogue` 遭拒） | FR-01, EC-01, EC-02 | `dev test core --no-check`（含新增 `test_vfs_storage_space.py::test_r1b_authorized_readonly_and_contributed_yscb_subpath`）+ `test_metadata_packaging` 全量 |
| **FT-02** | 單元 / 整合 | `dev/contributes/core.json` 動態掛載 `module.release:// -> yscb://release` 與 `dev/readonly`；非授權模組直寫 `manifest.json` / `module.release://` 遭拒；`dev create / manifest {show,set,dep,pip}` 穿隧成功並自動重鎖且禁改 `version` | FR-02, FR-03, EC-03 | `dev test dev --all-scopes` (`test_release.py::test_contributed_module_release_readonly_and_manifest_tunnel`) |
| **FT-03** | 單元 / 整合 | `dev change {add,list,clear}` 折疊演算法（`major>minor>patch>revision`、`critical>recommended>optional`、去重摘要）、`.changes/` 自 `@build.zip` 與正式 `.zip` 雙重排除、`dev release-check` 預設快檢、`--dry-run` 零寫入、`dev release` 產出純淨 `<ver>.zip`（無 `tests/`）+ `ins_parse_remote_index` 相容 `index.json` + `--sync-launcher`、`dev index-patch` 修補 | FR-03, FR-04, EC-04, EC-06 | `dev test dev --all-scopes` (`test_release.py::TestDevReleaseUnit.*`, `test_change_lifecycle_release_check_dry_run_and_index_patch`) |
| **FT-04** | 整合 / 異常 | 多模組依賴 DAG 正序發布與 `DEV_MODULE_RELEASED_EVENT` 下游訂閱觸發；2D `release.retention` 滑動視窗修剪與預設 `keep_all`；超 20 MiB 真實打包失敗時原子回滾 `manifest.json` 並保留 `.changes/` 與零半成品 `.zip`；OS 唯讀屬性防竄改與 Gate 3 嚴格單調性（含 `pruned`）守門；負向 `manifest dep/set` 參數校驗 | FR-04, EC-04, EC-05, EC-06, NFR-01 | `dev test dev --all-scopes` (`test_release.py::test_release_dag_order_and_event_emission`, `test_release_2d_retention_pruning_via_config`, `test_release_failure_rollback_and_negative_guards`) |
| **FT-05** | E2E (Clean-Room Dogfooding) | 實機以 `config://dev` `check.rule_overrides`（零硬編碼豁免 `core` 微內核規則）執行 `dev release --all --sync-launcher` 產出 `core` + `dev` 本地發布倉 → 於全新空白目錄執行真實 `python yscb.py init --provider=<release> --yscb-root=ys_codebase` → `install dev` → `dev create dog_mod` → `--profile dev check dog_mod --static-only` → `dev test dog_mod --list` → 實證終端效能樹（`Scope / %Parent / Total ms / dev.check`）與 `.cache/logs/{daily,perf}/*.jsonl` 真實落檔 | FR-05, EC-07, NFR-01 | `dev test dev --all-scopes` (`test_release.py::test_clean_room_yscb_dogfooding_and_flight_logs`) |
| **RT-01** | 靜態 / 稽核 / 回歸 | `dev check dev`（0 FAIL / 0 WARN）、`dev test dev --all-scopes` 全量 53 支、`dev test core --no-check` 日常 63 支、`test_metadata_packaging` 全量 16 支（含 7 E2E）、`verify_repo_meta.py`（`dev.md` Active Spec + `vfs/space/contributes.md` 1:1 對齊 + launcher 純標準庫稽核）與全異動 Python AST 零未使用匯入掃描 | FR-01, FR-05, EC-07, NFR-01, NFR-02 | `dev check dev` + `dev test dev --all-scopes` + `dev test core --no-check` + `verify_repo_meta.py` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `dev test core --no-check` **`63/63 PASSED`**（`69.86s`，含 `test_r1b_authorized_readonly_and_contributed_yscb_subpath` `453.4ms`）；`test_metadata_packaging` `--all-scopes` **`16/16 PASSED`**（`87.55s`，含 7 支 E2E）；0 failed / 0 errors / 0 skipped / 0 `ResourceWarning` | 2026-12-19 |
| **FT-02** | `Passed` | `test_contributed_module_release_readonly_and_manifest_tunnel` PASS（`14.76s`）：確認 `ro_attacker` 直寫 `module.source://ro_demo/manifest.json` 與 `module.release://ro_demo/hack.txt` 皆遭拒、`manifest.json` 具 OS 層級 `PermissionError` 唯讀鎖、`dev manifest {show,set,dep --optional --hint,pip}` 穿隧寫入標準 Core v2 `optional` 物件並通過 `dev check ro_demo` | 2026-12-19 |
| **FT-03** | `Passed` | `TestDevReleaseUnit` 3/3 PASS + `test_change_lifecycle_release_check_dry_run_and_index_patch` PASS（`7.24s`）：驗證折疊版號、雙重排除 `.changes/`、純淨發布包無 `tests/`、`ins_parse_remote_index` 相容、`--sync-launcher` 與 `index-patch` | 2026-12-19 |
| **FT-04** | `Passed` | `test_release_dag_order_and_event_emission` PASS（`23.98s`，DAG 順序 `["rel_base", "rel_app"]` 並觸發 `rel_listener` `@on_event(DEV_MODULE_RELEASED_EVENT)`）、`test_release_2d_retention_pruning_via_config` PASS（`13.67s`）、`test_release_failure_rollback_and_negative_guards` PASS（`13.97s`，21 MiB 超限真實回滾 + OS `PermissionError` 唯讀鎖 + Gate 3 單調性守門） | 2026-12-19 |
| **FT-05** | `Passed` | `test_clean_room_yscb_dogfooding_and_flight_logs` PASS（`39.32s`）：真實 `dev release` 發布 `core`+`dev`（零硬編碼例外，純走 `config://dev`）→ 空白目錄 `yscb.py init / install dev / dev create / --profile dev check / dev test --list` 全綠，實證效能樹輸出與 `.cache/logs/{daily,perf}/*.jsonl` 真實紀錄 | 2026-12-19 |
| **RT-01** | `Passed` | `dev check dev` **`PASS`**（`files=27, contract=ok, fails=0, warns=0`）；`dev test dev --all-scopes` **`53/53 PASSED`**（`193.05s`）+ Round 1–3 盲審修復後重跑 `test_release.py` **`9/9 PASSED`**、`test_r1b_authorized_readonly_and_contributed_yscb_subpath` **`PASS`**、`test_metadata_contributes_engine` **`PASS`**、`test_surface_cli_e2e_bootstrap` **`PASS`**（`123.03s`，驗證扁平工作區隔離）；`verify_repo_meta.py` **`PASS`**（`launcher pure-stdlib` & `living-spec 1:1 parity`）；AST 掃描 22 支異動 `.py` 0 unused imports | 2026-12-19 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 確認 Core 2.0 邊界對齊（14 協議、非保留 `yscb://<subdir>`、R1-b）、`dev 2.0` 變更集／唯讀 `manifest.json` 穿隧／純淨發布管線與事件解耦、`dev.md` 升格 Active Living Spec 及實機 `core_v2/yscb.py` Dogfooding 驗收結果 | `[測試通過]` | 開發者逐一驗收 9 步空白目錄實機試用（`dev release` 產出本地倉 → `yscb init / install dev / dev create / file-lock status / dev manifest / --profile dev check / dev build / dev test / dev change / dev release / dev index-patch / install hello_demo / --json / daemon hot vs cold --profile / .cache/logs/{daemon,daily,perf}`）並確認通過；延伸 UX 與路徑打磨另立新計畫接續 |
