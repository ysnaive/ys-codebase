# 專題調研與分析報告：Shard R03 — core/packaging、根啟動器 yscb.py 與維護發布腳本 Mode A 程式碼暨測試審計

> **調研主題**：Shard R03 — `core/packaging`、根啟動器 `yscb.py` 與 `scripts/` 維護發布腳本之 `Mode A` 靜態程式碼審計（`/code-audit`）暨測試套件審計（`/test-audit`）  
> **建立日期**：2027-01-02  
> **狀態帳本**：[plan.md](./plan.md)  

> **三步實質章節紀律**：本報告三節 1:1 對應 `aw.research-frame`（`§1` 問題界定）→ `aw.research-analyze`（`§2` 廣域盤點、深度實證剖析與反向反詰）→ `aw.research-conclude`（`§3` 結論收斂與拍板）；`§2` 採完全自由格式排版，依主題性質客觀呈現實證與分析，嚴禁硬湊無意義陪跑方案。

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：針對 YS-Codebase 2.0 單體儲存庫執行全倉唯讀 `Mode A`（允許收斂式破壞性清理，同步更新全倉呼叫端，零殘留轉發空殼）靜態品質審計。本分片（Shard R03）聚焦於微內核第四域套件與虛擬環境引擎（`core.packaging`）、純標準庫單檔根啟動器（`yscb.py`）、Day-0 冷啟動與 CI 發布管線腳本（`scripts/`），以及對應之 5 個測試檔案，逐行完成 100% 實體覆蓋之 `D1-D5` / `S1-S6` 程式碼診斷與 `T-01`–`T-06` 測試套件純化映射。
- **調研範疇與約束條件**：
  - **生產程式碼範疇（共 18 檔，13,441 實體行）**：
    1. `yscb/source/core/core/packaging/`（15 檔，9,888 實體行）：頂層 `yscb/source/core/core/packaging/__init__.py`（6L）；環境池子域 `env/__init__.py`（81L）、`env/gc.py`（327L）、`env/pool.py`（1,048L）、`env/probe.py`（183L）、`env/spec.py`（483L）；離線安裝器子域 `installer/__init__.py`（82L）、`installer/deployer.py`（986L）、`installer/engine.py`（1,837L）、`installer/mirror.py`（124L）、`installer/models.py`（1,109L）、`installer/provider.py`（1,523L）、`installer/solver.py`（829L）、`installer/tx_guard.py`（735L）、`installer/update_checker.py`（569L）。
    2. 根啟動器：`yscb.py`（2,946 實體行，100% Python 3.11+ 標準庫單檔引導啟動器）。
    3. 根維護與發布腳本：`scripts/bootstrap_cabin.py`（491 實體行）、`scripts/ci_release_pipeline.py`（832 實體行）。
  - **測試程式碼範疇（共 5 檔，8,012 實體行）**：
    1. `yscb/source/core/tests/test_packaging_env.py`（473 實體行，3 測試方法）
    2. `yscb/source/core/tests/test_packaging_installer.py`（5,466 實體行，17 測試方法）
    3. `yscb/source/core/tests/test_unplug.py`（885 實體行，1 測試方法）
    4. `yscb/source/core/tests/test_launcher_audit.py`（223 實體行，7 測試方法）
    5. `yscb/source/core/tests/test_surface_cli_e2e_launcher.py`（965 實體行，1 測試方法）
  - **硬性架構護欄與審計準則**：
    - 嚴守 100% 唯讀審計紀律與 `CodeQualityStandards.md` 四大反過度設計護欄：嚴禁以行數（LOC）作為拆檔理由，嚴守三大禁拆門檻（`Three No-Split Gates`）。
    - **單檔啟動器與跨平台防禦不變量**：`yscb.py` 刻意設計為零第三方相依、零頂層 `core` 匯入之單檔標準庫啟動器，審計聚焦其內部階段分解（`S1`）、資源釋放（`D4`）與協定同步，**嚴禁提議拆碎單檔啟動器**；同時完整保留 `AtomicPackageDeployer` 與 `ImmutableVenvPool` 之 Windows / `virtiofs` 四大防禦（鎖重試 + `.yscb_probe` + 就地同步、`lib64` 預建與 `symlinks=False` 降級、三層鎖序 `env_{hash16} -> env_dir_{dirname} -> env_build_{dirname}`）。
    - **雙重死碼與影響面驗證**：所有 `D2` 刪除或 `Mode A` 破壞性收斂均經 `python yscb.py ast refs` 與 `python yscb.py ast grep` 全倉雙重查驗，並對未納管之根目錄 `yscb.py`、`scripts/*.py` 與 `.github/workflows/*.yml` 執行逐檔全文掃描。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 公開契約邊界與單向分層拓撲盤點

1. **六域單向 DAG 與子套件隔離驗證（`D2` 拓撲健康度：`Pass`）**：
   - `core.packaging` 嚴格位於第四域（`foundation <- filesystem <- metadata <- packaging <- execution <- surface`），完全未逆向匯入 `execution` 或 `surface`（不知曉 `Task`、`Daemon` 或 `QUIESCE`）。
   - 子套件內部維持嚴格單向依賴 `core.packaging.installer -> core.packaging.env`：`env` 僅依賴 `foundation`、`filesystem.fs` 與 `metadata.config`（零 `installer` 逆向耦合），已由 `test_core_architecture.py:578-602` 靜態白名單與 `test_unplug.py:261-379` 實體拔除測試雙重鎖定。
2. **受控門面與跨邊界協定契約清單**：
   - `core.packaging.env`（PEP 562 延遲門面，`14` 個匯出符號）：`EnvBuildResult`、`EnvGarbageCollector`、`EnvGcPolicy`、`EnvGcResult`、`EnvHealthProbe`、`EnvHealthReport`、`EnvMetadata`、`EnvSpec`、`ImmutableVenvPool`、`acquire_env_lease_for_python`、`acquire_env_shared_lease`、`env_probe_ready_python`、`env_resolve_manifest_specs`、`touch_env_last_used`。
   - `core.packaging.installer`（PEP 562 延遲門面，`15` 個匯出符號）：`AtomicPackageDeployer`、`DependencySolver`、`DeploymentReport`、`IndexReleaseRecord`、`MigrationRollbackHandle`、`MirrorStore`、`OfflinePackageEngine`、`PackageRequest`、`ProviderClient`、`PurgeLevel`、`RemoteModuleIndex`、`UpdateCandidate`、`UpdateCheckReport`、`UpdateChecker`、`UpgradeTransition`。
   - `yscb.py` ↔ `core` 啟動協定耦合點：`BOOTSTRAP_PROTOCOL_VERSION == CORE_BOOTSTRAP_PROTOCOL_VERSION`（`2`）、`DEFAULT_PROVIDER_URL` 與 `DEFAULT_SELF_UPDATE_URL` 分離、`_GLOBAL_LAUNCHER_FLAGS | {"--approve", "--host-dir"} == _GLOBAL_RESERVED_FLAGS`、`.cache/core/env_verify_stamp.json` 懶驗證印記與 `.cache/core/update_check.json` 更新快取格式。
   - `scripts/` 外部入口契約：`.github/workflows/release-pipeline.yml`（`L43, 78, 83, 137`）直接呼叫 `scripts/ci_release_pipeline.py` 四大子命令（`detect`、`prepare-deps`、`verify-module`、`plan-publish`）；`prepare-deps`（`ci_release_pipeline.py:413`）與開發者 Day-0 初始化呼叫 `scripts/bootstrap_cabin.py`。

### 2.2 生產程式碼五維度靜態診斷矩陣（D1-D5 / Mode A）

經逐行審計全部 18 個生產程式碼檔案，共識別 **`P0`：4 項、`P1`：11 項、`P2`：3 項**（`D5` 工單／審計追蹤碼殘留檢查為 **0 違規 `Pass`**）：

| ID | 檔案與行號座標 (`File:Line`) | 維度 | 等級 | 核心壞味道與實證證據 (`Smell & Empirical Evidence`) | 重構法則 |
| :---: | :--- | :---: | :---: | :--- | :---: |
| **`F-01`** | `yscb.py:846-886`, `yscb.py:943-944` | `D4` | `[P0]` | **HTTP 例外與重導向 Socket 句柄洩漏暨 URL 憑證漏驗**：(1) `_fetch_bytes_from_source` 於 `except HTTPError as exc:` 未呼叫 `exc.close()` 即轉拋 `_BootstrapTransportError`（`HTTPError` 本身為開啟之 `addinfourl` 回應流；當 `_deploy_core_from_provider` 於 `L1319-1326` 輪詢候選檔名遭遇 HTTP 404 時將洩漏底層 Socket，在 `-W error::ResourceWarning` 下觸發致命錯誤）；(2) `_SafeRedirectHandler.redirect_request`（`L879-885`）超跳數或協定違規拋錯前未先關閉 `fp`；(3) `_validate_http_url`（`L846-858`）漏驗內嵌憑證 `user:pass@host`（與 `provider.py:128-135, 214, 1215` 防護不一致）。 | `S3` |
| **`F-02`** | `yscb/source/core/core/packaging/installer/models.py:52-1109` | `D1` | `[P0]` | **單檔混雜三大正交變更軸（違反 SRP/CCP）**：`models.py`（1,109L）同時承載 (1) 純凍結套件 DTO 值物件（`L52-392`）、(2) 遠端 `index.json` 與 `manifest.json` 序列化編解碼器（`L395-642`, `L1073-1102`）、以及 (3) 底層 `O_NOFOLLOW` 檔案描述子開啟、Inode 防抽換、路徑大小寫碰撞追蹤（`InsZipPathCollisionTracker`）與 Zip 壓縮炸彈串流檢驗引擎（`L645-1070`，逾 425L 純檔案／壓縮流 I/O 實作），且三大區塊零共享鎖或內部狀態。 | `S6` |
| **`F-03`** | `scripts/bootstrap_cabin.py:394`, `scripts/bootstrap_cabin.py:409-466` | `D4` | `[P0]` | **提早 `return` 繞過回滾導致宿主組態損毀**：Phase 1（`L409`）先以 `only_bootstrap_keys=True` 覆寫 `yscb.config.json`（僅留 `core` 與 `dev`，抹除其餘已安裝模組紀錄），但後續 `L416, 420, 444, 451, 461` 遇子行程 `rc != 0` 時直接 `return rc`，完全繞過 `L463` 之 `except BaseException:` 還原區塊，導致開發者原有 `yscb.config.json` 永久被截斷；且當全新檢出 `orig_host_bytes is None` 失敗時亦未清除半成品 `yscb.config.json`。 | `S3` |
| **`F-04`** | `scripts/ci_release_pipeline.py:31-127` | `D4` | `[P0]` | **自建 `SemVer4`／約束解析器與微內核契約不一致暨裸 HTTP 請求**：(1) `_SEMVER4_RE`（`L31`）拒絕合法 Core 2.0 預發行版號（如 `2.0.0.0-rc.1`）；(2) `_CLAUSE_RE`（`L33`）漏列 PEP 440 `~=`、`^=` 與萬用字元 `2.0.*`，且當 `manifest.json` 含 `~=2.0.0.0` 時，`~` 分支誤吃前綴並將 `"=2.0.0.0"` 傳入 `SemVer4.parse` 直接拋出未捕捉 `ValueError` 中斷發布管線；(3) `_fetch_remote_bytes`（`L118`）使用裸 `urlopen` 未隔離環境 Proxy、未限重導向跳數亦無回應體積上限。 | `S3` |
| **`F-05`** | `yscb/source/core/core/packaging/installer/solver.py:788-829` | `D1` / `D2` | `[P1]` | **無狀態類別門面與 1 行 `_ = self` 轉發空殼**：`DependencySolver` 零欄位零狀態，`resolve_install_plan` 與 `reconcile_installed_dependencies` 皆以 `_ = self` 單行轉發至同檔純函式 `ins_resolve_install_plan_with_overrides` 與 `ins_reconcile_installed_with_overrides`。`Mode A` 下應消除無狀態類別包裝並收斂為純函式匯出。 | `S2` |
| **`F-06`** | `yscb/source/core/core/packaging/env/pool.py:517-524` | `D2` | `[P1]` | **重複匯出之 `@staticmethod` 1 行轉發空殼**：`ImmutableVenvPool.compute_env_spec` 與 `ImmutableVenvPool.resolve_group_specs` 僅單行轉發 `env_compute_spec_from_deps` 與 `env_resolve_manifest_specs`（後者已並列匯出於 `core.packaging.env.__all__`，造成 `core/surface/bootstrap/` 內部呼叫端分裂為兩套寫法）。 | `S2` |
| **`F-07`** | `yscb/source/core/core/packaging/env/spec.py:480-483`, `pool.py:368-381`, `installer/models.py:1105-1109` | `D2` / `D3` | `[P1]` | **三層冗餘刪樹包裝與廢棄參數**：`env_robust_rmtree` 含無效死參數 `_ = clear_readonly_files` 並單行轉發 `robust_rmtree_nofollow`；`pool.py:_rmtree_staging_with_retry` 在外層手寫 4 次 `0.015 * (attempt + 1)` 迴圈（與 `robust_rmtree_nofollow` 內建重試完全重複）；`models.py:ins_robust_rmtree` 亦為 `robust_rmtree_nofollow(Path(raw_dir), max_retries=4)` 之薄殼。 | `S2` / `S3` |
| **`F-08`** | `yscb/source/core/core/packaging/installer/deployer.py:851-964`, `engine.py:414-416`, `solver.py:184-186` | `D2` | `[P1]` | **模組內單呼叫端 1 行轉發方法**：`AtomicPackageDeployer.materialize_module` 僅單行呼叫無其他呼叫者之 `_materialize_internal`；`OfflinePackageEngine._is_module_healthy_on_disk` 與 `_InsSolverContext.has_healthy_materialized_version` 均為 `ins_is_module_healthy_on_disk` 之 1 行轉發殼。 | `S2` |
| **`F-09`** | `scripts/ci_release_pipeline.py:130-137`, `scripts/ci_release_pipeline.py:482` | `D2` | `[P1]` | **雙重驗證 0 引用死碼與恆空結果欄位**：`_fetch_remote_json`（`L130-137`）於全倉零呼叫者；`verify_module` 輸出字典之 `"failed_step": None`（`L482`）於例外路徑從未賦值，屬死狀態欄位。 | `S2` |
| **`F-10`** | `yscb/source/core/core/packaging/env/pool.py:597-731`, `pool.py:748-1048` | `D1` / `D3` | `[P1]` | **跨協作者直取私有欄位暨建置／修復鎖骨架重複**：模組級函式 `env_try_acquire_gc_locks_nonblocking`、`acquire_env_shared_lease`、`acquire_env_lease_for_python`、`env_repair_under_lock` 直接存取 `pool._yscb_root`、`pool._cache_dir` 與 `pool._next_staging_seq()`；且 `ensure_env`（135L）與 `env_repair_under_lock`（184L）重複約 80 行鎖取得、`.venv` 建目錄、`.staging_*` 命名與 `.staging_gc_orphan_*` 退避清理骨架。 | `S3` |
| **`F-11`** | `yscb/source/core/core/packaging/installer/provider.py:988-1019`, `provider.py:1321-1523` | `D1` / `D3` | `[P1]` | **私有欄位穿透、重複搜尋根推導與 203 行 5 層巢狀分派**：`ins_collect_build_candidate_roots` 直取 `provider._host_dir` 與 `provider._default_provider`；`ProviderClient.fetch_package_zip`（203L，巢狀達 5 層）不僅未復用 `ins_collect_build_candidate_roots` 而在 `L1357-1388` 重寫 32 行 `build_source_roots` 推導，更將 `@build`、HTTP 遠端、本機預編譯包、本機 `source/` 動態打包四種策略塞入單一巨型方法。 | `S1` / `S3` |
| **`F-12`** | `yscb/source/core/core/packaging/installer/tx_guard.py:372-403, 475-500, 679-706`, `deployer.py:446-493, 535-587` | `D3` | `[P1]` | **備份樹複製與就地同步清理骨架高度重複**：`tx_guard.py` 三處（`ins_capture_tx_workspace_guard`、`_copy_private_tree_to_stage`、`ins_capture_module_storage_local_backup`）重複 `walk_nonsymlink_dir_tree` + 禁連結限額讀寫 + `0o600` 權限收緊迴圈；`deployer.py` 兩處（`_restore_files_from_backup` 與 `_inplace_atomic_sync_directory`）重複約 50 行帶 `casefold` + `samefile` 別名保護之多餘檔案與空目錄後序清除迴圈。 | `S3` |
| **`F-13`** | `yscb/source/core/core/packaging/installer/update_checker.py:169-225, 324-362`, `provider.py:1156-1228` | `D3` | `[P1]` | **HTTP 限額串流器與索引活躍版本蒐集三處重複**：`update_checker.py:_fetch_remote_or_local_yscb_bytes` 重寫與 `ProviderClient._http_stream_bytes` 同構之 55 行 `Content-Length` + `stream_deadline` + `64KiB` 分塊讀取迴圈；另 `update_checker.py:324-362`、`engine.py:173-195` 與 `solver.py:345-356` 三處重複雙重掃描 `index.versions` 與 `index.releases.values()` 過濾非 `build` 活躍版本。 | `S3` |
| **`F-14`** | `yscb/source/core/core/packaging/installer/engine.py:1142-1226, 1327-1500, 1639-1739`, `env/gc.py:187-327` | `D1` / `D3` | `[P1]` | **超長多階段編排方法違反 SLAP 與 `<=3` 層巢狀上限**：`OfflinePackageEngine.restore`（174L，含空模組孤兒清理、`pruned` 同三元組降級重試、閉包對齊三階段）、`_materialize_desired_from_mirror_impl`（101L，與 `_stage_to_mirror` 重複側車 `.accepted_sha256` 驗簽與依賴覆寫）、`install`（`L1184-1194` 內聯重寫 `_make_installed_provider_resolver`）、以及 `EnvGarbageCollector.collect`（141L，4 層巢狀混雜分群排序與三鎖 TOCTOU 驅逐）。 | `S1` / `S4` |
| **`F-15`** | `yscb.py:1804-1992, 2091-2202, 2327-2454` | `D1` / `D3` / `D5` | `[P1]` | **啟動器硬編碼上層業務旗標耦合暨深層巢狀**：(1) `_BOOT_VALUE_PREFIX_FLAGS`（`L2440-2454`）於 Tier-0 啟動器硬編碼約 65 個上層選配模組專屬旗標（如 `--plan`、`--grep`、`--aliases`、`--client-secret`），新模組增補帶值旗標易靜默失步（`D5`）；(2) `_delegate_to_microkernel` 快篩說明分支（`L2364-2416`）達 **6 層巢狀**；(3) `_handle_init`（189L）混雜鎖前旗標解析與鎖內組態修補；(4) `_handle_self_update`（`L2131`）未在下載前預驗 `--sha256` 為合法 64 碼十六進位字串。 | `S1` / `S4` |
| **`F-16`** | `yscb/source/core/core/packaging/env/gc.py:94`, `yscb.py:1572-1576` | `D5` | `[P2]` | **未具名之 Win32 魔術常數**：`env/gc.py:94` 直接硬寫 `win_err in (5, 32, 33, 145)`；`yscb.py:1572-1576` 直接硬寫 `0x00100000 | 0x00001000`、`== 5`、`== 0x00000102`，應提昇為具名 `Final` 常數。 | `S5` |
| **`F-17`** | `yscb/source/core/core/packaging/installer/engine.py:124, 1208, 1307, 1479`, `solver.py:330`, `update_checker.py:527` | `D3` | `[P2]` | **冗餘 `O(N^2)` 排序鍵與重複優先序函式**：`engine.py` 三處 `sorted(staged_items, key=lambda it: (..., staged_items.index(it)))` 在 Python Timsort 穩定排序下無謂執行 `O(N^2)` 線性查找；且 `core` 置首排序鍵於 `engine.py`、`solver.py`、`update_checker.py` 重複定義三次。 | `S3` |
| **`F-18`** | `scripts/ci_release_pipeline.py:400, 544, 783, 819`, `yscb/source/dev/tests/test_release.py:14` | `D4` / `D5` | `[P2]` | **非原子 JSON 落盤與跨模組測試穿透私有子模組**：`ci_release_pipeline.py` 多處以裸 `write_text` 覆寫 `yscb.config.json` 與結果檔（未採 `.tmp -> os.replace`）；另外部模組測試 `yscb/source/dev/tests/test_release.py:14` 繞過公開門面直連 `core.packaging.installer.models.ins_parse_remote_index`。 | `S3` / `S6` |

### 2.3 D2 死碼雙重驗證與 Mode A 同步更新呼叫端清單（Callers to Update in Sync）

以下所有 `D2` 刪除與 `Mode A` 破壞性收斂目標，皆已完成 **`python yscb.py ast refs` 靜態圖譜 + `python yscb.py ast grep` 全倉字面掃描 + 未納管根目錄 `yscb.py` / `scripts/*.py` / `.github/workflows/*.yml` 全文檢索** 雙重驗證：

| 目標符號與位置 | 處置類型 | 靜態圖譜 / 全文雙重驗證結果 | 全倉需同步更新之呼叫端座標 (`Callers to Update in Sync`) |
| :--- | :---: | :--- | :--- |
| `scripts/ci_release_pipeline.py:130-137`<br>`_fetch_remote_json` | `D2` 直接刪除 | **0 引用**（非 POCO、非反射、非 CLI 子命令入口） | **無**（全倉 0 呼叫端，直接刪除） |
| `yscb/source/core/core/packaging/installer/deployer.py:851-953`<br>`AtomicPackageDeployer._materialize_internal` | `S2` 內聯刪除 | 僅同類別 `materialize_module` 單一呼叫端，0 外部或測試引用 | `yscb/source/core/core/packaging/installer/deployer.py:964`（直接內聯至 `materialize_module`） |
| `yscb/source/core/core/packaging/installer/engine.py:414-416` `_is_module_healthy_on_disk`<br>`solver.py:184-186` `has_healthy_materialized_version` | `S2` 轉發殼刪除 | 僅模組內私有呼叫，0 跨檔引用 | `yscb/source/core/core/packaging/installer/engine.py:455, 1060`；`yscb/source/core/core/packaging/installer/solver.py:374`（直接改呼 `ins_is_module_healthy_on_disk`） |
| `yscb/source/core/core/packaging/env/spec.py:480-483` `env_robust_rmtree`<br>`pool.py:368-381` `_rmtree_staging_with_retry`<br>`installer/models.py:1105-1109` `ins_robust_rmtree` | `S2` / `S3` 收斂刪除 | 未匯出於 `__all__`；`deployer.py` 測試中有 1 處 `mock.patch.object` 需同步更新 | **生產端**：`env/gc.py:41, 104`；`env/pool.py:49, 144, 374, 460, 469, 697, 987, 1020`；`installer/deployer.py:54, 146, 150, 170, 232, 276, 297, 461, 480, 546, 554, 577, 592, 646, 650, 653, 672, 703, 709, 718, 735, 875, 950`；`installer/tx_guard.py:41, 143, 211, 239, 257, 332, 409, 521, 537, 567, 571, 581`；`installer/engine.py:63, 409`<br>**測試端**：`yscb/source/core/tests/test_packaging_installer.py:5165, 5180`（改 patch `dep_mod.robust_rmtree_nofollow`） |
| `yscb/source/core/core/packaging/env/pool.py:517-524`<br>`ImmutableVenvPool.compute_env_spec` & `resolve_group_specs` | `Mode A` `S2` 移除靜態轉發殼 | 全倉共 12 檔引用；統一收斂至 `core.packaging.env` 匯出之 `env_compute_spec_from_deps` 與 `env_resolve_manifest_specs` | **門面**：`yscb/source/core/core/packaging/env/__init__.py:20-80`（匯出 `env_compute_spec_from_deps`）<br>**生產端**：`installer/engine.py:794, 1138, 1630`；`surface/bootstrap/contract_compiler.py:1192`；`surface/bootstrap/system_groups.py:1127, 1199, 1245`；`surface/bootstrap/system_pkg_ops.py:908, 1024, 1121`；`env/spec.py:303`（錯誤訊息字串）<br>**測試與文件端**：`tests/test_packaging_env.py:111, 112, 114, 115, 150, 175, 193, 227, 288, 320, 326, 362, 411, 460`；`tests/test_packaging_installer.py:1441, 2014, 2347, 2956, 2957, 3593, 4571, 4626`；`tests/test_unplug.py:295`；`tests/test_surface_bootstrap.py:2543`；`tests/test_surface_cli_e2e_bootstrap.py:2104, 2502`；`tests/test_surface_cli_e2e_obs.py:340, 834, 1118`；`docs/core/packaging.md:56` |
| `yscb/source/core/core/packaging/installer/solver.py:788-829`<br>`DependencySolver` | `Mode A` `S2` 移除無狀態類別空殼 | 全倉僅 `engine.py`、`installer/__init__.py`、`test_packaging_installer.py` 與 `docs/core/packaging.md` 引用（`surface` 零引用） | **門面與生產端**：`installer/__init__.py:27, 33, 68`（改匯出純函式 `ins_resolve_install_plan_with_overrides` / `ins_reconcile_installed_with_overrides` 或正名為 `resolve_install_plan` / `reconcile_installed_dependencies`）；`installer/engine.py:69, 262, 657, 725`<br>**測試與文件端**：`tests/test_packaging_installer.py:105, 1083, 3202, 3518, 3581, 3619, 3829, 5034`；`docs/core/packaging.md:34, 106` |
| `yscb/source/core/core/packaging/installer/models.py:645-1070`<br>抽離 `zip_guard.py`（`InsZipPathCollisionTracker` + `ins_*_zip_*` + `ins_open_verified_regular_fd`） | `Mode A` `S6` 正交拆檔 | 皆為子域內部 `ins_*` 輔助函式，未列入 `installer/__init__.py:__all__` | **生產端**：`installer/deployer.py:48-56`；`installer/engine.py:60-65`；`installer/provider.py:56-64`；`installer/solver.py:33`<br>**測試端**：`tests/test_packaging_installer.py:117`（`ins_verify_zip_archive`）；另 `yscb/source/dev/tests/test_release.py:14` 應改經受控契約驗證而非直連 `installer.models` |

### 2.4 無損重構處方（S1-S6）與反向證偽（Adversarial Falsification）

1. **核心處方摘要（100% 行為與錯誤語意等價）**：
   - **`[P0]` 資源與狀態正確性修復（`F-01`, `F-03`, `F-04`）**：
     - `yscb.py`：於 `_fetch_bytes_from_source` 之 `except HTTPError as exc:` 先執行 `try: exc.close() except OSError: pass`；於 `_SafeRedirectHandler` 拋出 `_BootstrapSecurityError` 前關閉 `fp`；於 `_validate_http_url` 補齊 `parsed.username` / `parsed.password` / `"@" in (parsed.netloc or "")` 攔截。
     - `scripts/bootstrap_cabin.py`：以 `succeeded = False` 搭配 `try ... finally:` 包覆 `L409` 後所有階段；凡 `!succeeded`（無論拋出例外或任一 `_run_cabin_cli` 回傳非零 `rc`），若 `orig_host_bytes is not None` 則經原子寫入還原 `yscb.config.json`，若 `orig_host_bytes is None` 則刪除半成品 `yscb.config.json`。
     - `scripts/ci_release_pipeline.py`：對齊 `yscb.py:_BOOT_SEMVER4_RE` 支援預發行版號比較，將 `_CLAUSE_RE` 升級為 `(>=|<=|!=|==|~=|\\^=|\\^|~|>|<)` 並支援 `2.0.*` 萬用字元與 `~=` 相容修訂語意；`_fetch_remote_bytes` 改用 `ProxyHandler({})` + 跳數上限 + `MAX_JSON_BYTES`/`4MiB` 串流限額讀取。
   - **`[P0]` / `[P1]` 正交拆檔與無殼收斂（`F-02`, `F-05`–`F-09`）**：
     - 將 `installer/models.py` 拆分為純資料契約／JSON 編解碼（`models.py`）與 `O_NOFOLLOW` Zip 串流安全檢驗引擎（`zip_guard.py`），不留任何轉發別名。
     - 移除 `DependencySolver` 無狀態類別殼、`ImmutableVenvPool` 兩處靜態轉發殼、三處 `*_robust_rmtree` 包裝殼與 `_fetch_remote_json` 死碼。
   - **`[P1]` 同構骨架聚合與階段分解（`F-10`–`F-15`）**：
     - `env/pool.py` 公開唯讀 `yscb_root` / `cache_dir` 屬性消除私有欄位穿透，並抽取共用鎖堆疊與 `.staging_*` 清理管理器供 `ensure_env` 與 `env_repair_under_lock` 共用（`S3`）。
     - `installer/tx_guard.py` 合併三處 `0o600` 無連結樹複製（嚴格保留 `20% Divergence Guard`：`config`/`storage` 過濾 `IGNORED_FS_PREFIXES`，`storage.local` 僅過濾 `is_atomic_staging_filename` 以完整保留隱藏 SQLite 附屬檔）；`deployer.py` 合併兩處後序多餘檔案／空目錄清除；`provider.py` 與 `update_checker.py` 共用單一有界 HTTP 串流讀取器，並將 `fetch_package_zip`、`OfflinePackageEngine.restore`、`EnvGarbageCollector.collect`、`yscb.py:_handle_init` 與 `_delegate_to_microkernel` 依 `S1`/`S4` 分解為 3–4 個具名線性階段（巢狀壓回 `<= 3` 層）。
2. **反向證偽紀錄（False-Positive Falsification — 嚴禁誤拆之內聚元件）**：
   - **證偽 1：嚴禁拆碎 `yscb.py`（2,946L）或令其匯入 `core` 以消除 `_BootSemVer4` / `_rmtree_safe` / `_precompile_dir_bytecode` 重複**：`yscb.py` 必須在 `.modules/core` 尚未存在或損毀時獨立完成 Day-0 引導與自癒，屬跨進程單檔標準庫不變量（`test_launcher_audit.py` 強制驗證零頂層非標準庫匯入）。任何將 `yscb.py` 拆分為多檔或反向依賴 `core` 之提議均屬架構違規。
   - **證偽 2：嚴禁按行數強拆 `OfflinePackageEngine`（`engine.py`，1,837L）**：`OfflinePackageEngine` 之 `install`、`update`、`restore`、`remove`、`reload_from_mirror`、`rollback` 與 `migration_rollback_scope` 共享同一把可重入 `_op_lock`、`package_engine.lock`、`_op_lock_depth`、`_tx_seq` 與 `_active_scope_mirror_journal`，完全命中 **`Three No-Split Gates` 第一門檻（共享單一交易／進程鎖與記憶體狀態之狀態機）**，僅應在檔內做 `S1` 階段提煉，不得拆成多個假子類別或 `partial` 碎片。
   - **證偽 3：嚴禁簡化 `AtomicPackageDeployer`（`deployer.py`）之就地同步與探針邏輯**：`_replace_dir_with_lock_retry` + `_is_handle_locked_directory_rename`（`.yscb_probe`）+ `_inplace_atomic_sync_directory` 為 Windows NTFS 目錄句柄佔用與 Linux 容器 `virtiofs` 掛載之核心防線（`DN-03`），絕不可退化為裸 `os.replace`。
   - **證偽 4：`D5` 追蹤碼與歷史註解掃描**：全數 18 個生產檔案經掃描確認 **0 處** `FR-XX`、`EC-XX`、`DR-XX`、`REV-XX`、`DN-XX`、`TODO`、`FIXME` 或 `HACK` 殘留，符合零工單註解不變量。

### 2.5 測試套件六大壞味道審計（T-01..T-06）與 scripts/ 覆蓋率缺口

針對指派之 5 個測試檔案（合計 8,012 實體行、29 個 `test_*` 方法）與 `scripts/` 進行逐行逆向核驗，彙整六大測試壞味道如下：

1. **`T-01`（空泛／靜默跳過斷言）**：
   - **正面實證**：5 檔均透過自建 `check(...)`、`expect_yscb_code(...)` 與真實磁碟檔案／SHA-256／子行程退出碼驗證副作用，**零目標受測物 Mock（Zero Target-Under-Test Mocking）**、亦無 `assertIsNotNone(res)` 敷衍斷言。
   - **檢出問題**：`yscb/source/core/tests/test_packaging_installer.py:895` 將 `can_make_sym = False` 硬編碼為常數 `False` 傳入 `_run_clean_env_update_checker_checks`（`L1110`），導致 `L326-346` 整段 `if can_make_sym:` 符號連結拒絕對應測試分支成為 **100% 永不執行之靜默跳過死碼**（真實測試已另寫於 `L5421-5439` 之 `test_installer_provider_and_deployer_symlink_guards`）。
2. **`T-02`（碎片化、跨子系統大雜燴傾倒與重複夾具建置 — 最嚴重熱點）**：
   - **`test_packaging_installer.py`（5,466L）跨子系統越界傾倒（違反 1:1 子系統歸屬不變量）**：歷史批次修訂將非 `installer` 測試大量塞入本檔（約 **1,950 行／佔全檔 36%** 屬於其他三個子系統），甚至在 `L128-129` 跨測試檔匯入私有符號 `from test_metadata_contributes import _UniqueRulesPoint` 與 `from test_packaging_env import _build_pure_wheel`：
     - **誤置之 `core.metadata.config` 測試（應遷回 `test_metadata_config.py`）**：保留ID攔截與 `yscb.config.local.json` 越權攔截（`L1346-1380`）、`SnapshotVault` 過期淘汰／指紋防竄改／`unlink` 失敗回滾／`.tmp_prev_config_*` 孤兒保留（`L1381-1399`, `L2854-2867`, `L4364-4393`, `L4650-4676`）、`pip_dependencies` 旗標語法與 `parse_manifest_dict` 欄位別名（`L1882-1904`, `L2257-2318`）、`ConfigStore` 扁平與巢狀優先序／VO Schema／非標準整數鍵／空白鍵／`$ref` 菱形快取與 `Decimal` 溢位防護／異質 Tuple 機密遮罩／`extract_json_schema_defaults`／漂移偵測（`L2639-2671`, `L3121-3142`, `L3225-3260`, `L3362-3386`, `L3437-3452`, `L3551-3569`, `L3778-3827`, `L3971-3987`, `L4184-4252`, `L4958-4978`）。
     - **誤置之 `core.metadata.contributes` 測試（應遷回 `test_metadata_contributes.py`）**：`Optional` + `UNIQUE` 合併（`L1315-1336, 1402-1432`）、`None`-first Union 元數據增補（`L1847-1872, 1906-1934`）、`uri_schemes` 部分覆寫與點號路徑綁定（`L2673-2715`, `L3144-3156`）、`locales` 語系包驗證與 `@donor:` 注入免疫（`L2901-2947`, `L3045-3119`, `L3262-3360`, `L3390-3435`）、區間集 AST 正則 ReDoS 分析器與 `uniqueItems` 數值正規化（`L3634-3776`）、`UNIQUE` 陣列部分覆寫／循環 `anyOf`/`$ref`／懸空與自循環 `$ref` Fail-Closed／唯讀空間 `compose` 閉包防護／`_disk_bundles` 快取失效（`L3894-4182`, `L4263-4362`）。
     - **誤置之 `core.packaging.env` 測試（應遷回 `test_packaging_env.py`）**：`get_site_packages_dirs`（`L1436-1446`）、唯讀父目錄 GC 跳過保護（`L2008-2049`）、`touch_env_last_used` 節流與 `acquire_env_shared_lease` / `acquire_env_lease_for_python` 共享租約防 GC（`L2345-2447`, `L2525-2536`）、同雜湊跨群組租約隔離（`L2949-2970`, `L3158-3162`）、PEP 503 `extras` 合併（`L3592-3599`）、活躍目錄租約阻擋損毀環境驅逐（`L4618-4647`）。
   - **檔內夾具與巨型單體方法重複**：`test_packaging_installer.py` 內含 **4 套重複 Zip 封裝輔助函式**（`_build_module_zip_bytes` 使用磁碟 `tempfile.mkstemp` 而非記憶體 `BytesIO`、`_build_foo_zip`、`_publish_local_pkg`、`_pack_min_zip`）、**2 套重複 HTTP 測試伺服器**（`_start_test_http_mirror` 與 `L2870` 內聯 `_RepoHttpHandler`）、以及 **16 處複製貼上之 `OfflinePackageEngine` 五件套初始化樣板**；同時 `test_packaging_env.py`（`_verify_packaging_env_pool_probe_and_gc` 294L）與 `test_surface_cli_e2e_launcher.py`（`_verify_yscb_e2e_lifecycle` 698L）皆為缺乏 `subTest` 邊界之長鏈條單體測試。
3. **`T-03`（墓碑測試與分拆殘留死匯入）**：
   - 5 檔均無 `assertFalse(hasattr(...))` 墓碑斷言，但存在嚴重分拆殘留：
     - `yscb/source/core/tests/test_surface_cli_e2e_launcher.py:4-147` 殘留 **88 個完全未使用之頂層匯入**（源自早期 E2E 大檔拆分時整塊複製標頭）及死區域變數 `top_sp`（`L685, 706`）。
     - `yscb/source/core/tests/test_packaging_installer.py` 頂層含 13 個未使用匯入，且檔案中段 `L4982-4983` 殘留重複之 `from contextlib import contextmanager` 與 `from typing import Iterator` 拼接痕跡。
4. **`T-04`（跨層逆向耦合與靜態文件 Grep）**：
   - 5 檔均未逆向耦合選配業務模組，亦無以 Markdown 文字 Grep 替代邏輯測試之違規（`test_packaging_installer.py:2333-2343` 驗證 `core/configurable/config.project.json.tmpl` 與 `.yscbignore` 屬於套件資產契約檢查，惟宜歸入 `test_metadata_config.py`）。
5. **`T-05`（工作區污染與沙盒清理衛生）**：
   - 5 檔皆在隔離沙盒目錄執行，未污染真實工作區；惟 `test_packaging_installer.py` 有 3 處資源清理瑕疵：(1) `L2885-2899` 內聯 `ThreadingHTTPServer` 關閉後未對 `srv_th` 執行 `.join()`；(2) `L3497-3502` 先啟動 `heal_srv` 與 `sbx_ctx.start()` 後才進入 `try:`；(3) `L5368` 繞過框架 `self.temp_dir` 自行建立 `tempfile.TemporaryDirectory(prefix="y2_")`。
6. **`T-06`（負向邊界缺口與 `scripts/` 零測試覆蓋盲區）**：
   - **根目錄 `scripts/` 測試覆蓋盲區**：
     - `scripts/ci_release_pipeline.py`（832L）：**全倉 0% 自動化測試覆蓋**（正因此導致 `F-04` 之 `~=2.0.0.0` 崩潰缺陷與 `F-09` 之 `_fetch_remote_json` 死碼未被攔截）。
     - `scripts/bootstrap_cabin.py`（491L）：僅 `test_launcher_audit.py:171` 檢查 Python 3.11 f-string 語法與 `dev` 靜態檢查，**0% 行為單元測試**（正因此導致 `F-03` 非零 `rc` 提早返回覆毀 `yscb.config.json` 未被攔截）。
     - `test_launcher_audit.py:168-175` 漏將 `scripts/ci_release_pipeline.py` 納入純標準庫匯入與 Python 3.11 f-string 靜態守門。
   - **`core.packaging` 與 `yscb.py` 負向邊界缺口**：
     - `env`：缺少 `EnvHealthProbe.check_deep` 子行程逾時強殺（`probe.py:136-144`）、非法 `import_modules` 識別字白名單拒絕（`probe.py:41-47`）、以及 `env_repair_under_lock` 升格失敗時還原 `evict_dir`（`pool.py:1005-1017`）之負向測試。
     - `installer`：缺少 `_MAX_SOLVER_STEPS`（`4096`）回溯步數耗盡（`solver.py:501`）、`_MAX_RECONCILE_ROUNDS`（`32`）傳遞收斂超限（`engine.py:704`）、HTTP 重導向超 5 跳／HTTPS 降級 HTTP／重導向內嵌帳密攔截（`provider.py:159, 189, 200`）、以及 FIFO／裝置檔 Zip 項目與 `ZIP_STORED` 大小不符攔截（`models.py:833-845`）之負向測試。
     - `yscb.py`：缺少 `BOOTSTRAP_PROTOCOL_VERSION` 不符（退出碼 `2`）、非人類環境無 `--allow-bootstrap-mutation` 阻斷（退出碼 `4`）、`env_verify_stamp.json` 漂移自動 `restore` 於 `--json` 下保持 `stdout` 純淨、以及 `self-update` 下載缺 `def main` 腳本之 AST 結構拒絕測試。

#### 檔案級 1:1 整併總表（共 5 檔：Keep 3 / Merge 2 / Delete 0）

| 現有測試檔案 (`Existing File`) | 實體行數 | 目標 1:1 子系統檔案 (`Target File`) | 檢出壞味道 ID | 處置決策 (`Action`) | 核心整併與純化動作摘要 |
| :--- | :---: | :--- | :---: | :---: | :--- |
| `yscb/source/core/tests/test_packaging_env.py` | 473L | `yscb/source/core/tests/test_packaging_env.py` | `[T-02]`, `[T-06]` | **`Keep`** | 保留為 `core.packaging.env` 唯一權威測試檔；接收自 `test_packaging_installer.py` 遷回之 6 組 `env` 租約／GC 案例，以 `subTest` 拆分 294L 單體驅動函式並補齊 `probe.py` / `repair` 負向測試。 |
| `yscb/source/core/tests/test_packaging_installer.py` | 5,466L | `yscb/source/core/tests/test_packaging_installer.py`<br>*(跨子系統段落遷回 `test_metadata_config.py`、`test_metadata_contributes.py`、`test_packaging_env.py`)* | `[T-01]`, `[T-02]`, `[T-03]`, `[T-05]`, `[T-06]` | **`Merge`** | 剝離約 1,950L 越界之 `metadata.{config,contributes}` 與 `packaging.env` 案例歸還各權威測試檔；刪除 `L326-346` 永假 `can_make_sym` 死分支與 `L4982` 重複匯入；統一 4 套 Zip 建置器、2 套 HTTP 伺服器與 16 處引擎初始化夾具；補齊求解步數／HTTP 降級／特殊 Zip 項目負向案例。 |
| `yscb/source/core/tests/test_unplug.py` | 885L | `yscb/source/core/tests/test_unplug.py` | `[T-02]` *(輕微)* | **`Keep`** | 保留 15 階段由上而下實體拔除架構驗證套件；於 `Mode A` 移除 `ImmutableVenvPool.resolve_group_specs` 轉發殼時同步更新 `L295` 探針字串。 |
| `yscb/source/core/tests/test_launcher_audit.py` | 223L | `yscb/source/core/tests/test_launcher_audit.py` | `[T-06]` | **`Keep`** | 保留啟動器靜態 AST／型別／協定同步守門；將 `scripts/bootstrap_cabin.py` 與 `scripts/ci_release_pipeline.py` 一併納入純標準庫匯入與 Python 3.11 f-string 靜態稽核，並增補根腳本行為測試（或獨立建立 `test_root_scripts.py`）。 |
| `yscb/source/core/tests/test_surface_cli_e2e_launcher.py` | 965L | `yscb/source/core/tests/test_surface_cli_e2e_launcher.py` | `[T-02]`, `[T-03]`, `[T-06]` | **`Merge`** | 清除 `L4-147` 共 88 個分拆殘留死匯入與 `L685, 706` 死變數 `top_sp`；將 698L `_verify_yscb_e2e_lifecycle` 按生命週期階段模組化並加上 `subTest`，補齊啟動協定不符、非人類審批閘門、`--json` 懶驗證自癒與 `self-update` AST 拒絕負向 E2E 測試。 |

### 2.6 方法級 1:1 測試整併與負向邊界補齊映射表（Method-Level 1:1 Consolidation Map）

下表完整涵蓋 5 個受審測試檔之全部 **29 個現有測試方法** 與待補齊之 `T-06` 案例：

| 來源檔案與方法座標 | 現有測試方法 / 驅動函式 | 壞味道 | 目標檔案與整併處方 (`Keep` / `Method-Merge` / `Split-Relocate`) |
| :--- | :--- | :---: | :--- |
| `test_packaging_env.py:402` (`L99-392`) | `test_packaging_env_pool_probe_and_gc` | `[T-02]` | **`Keep` + 階段化 `subTest`**：拆分為 `EnvSpec` 正規化、`ensure_env` 建置／取消／並發、`EnvHealthProbe` 快深測修復、`EnvGarbageCollector` 保留與淘汰四組清晰 `subTest` 段落，並同步將 `ImmutableVenvPool.compute_env_spec` / `resolve_group_specs` 更新為 `env_compute_spec_from_deps` / `env_resolve_manifest_specs`。 |
| `test_packaging_env.py:405-435` | `test_pool_evict_corrupt_dir_checks_error_detail_code` | 無 | **`Keep`**：精確驗證鎖逾時轉 `ENV_BUILD_FAILED` 與非逾時錯誤透傳。 |
| `test_packaging_env.py:438-473` | `test_env_gc_and_site_packages_symlink_guards` | `[T-02]` | **`Method-Merge`**：保留並吸收自 `test_packaging_installer.py` 遷回之 `get_site_packages_dirs`、唯讀父目錄 GC 保護、`touch_env_last_used`、`acquire_env_shared_lease`、`acquire_env_lease_for_python` 與活躍目錄租約阻擋損毀環境刪除，另新增 `test_env_probe_timeout_and_repair_rollback_negatives`（`[T-06]`）。 |
| `test_packaging_installer.py:5324` (`L2248-2447`) | `test_manifest_parser_core_metadata_and_env_leases` | `[T-02]` | **`Split-Relocate`**：本方法 **0% 測試 `installer` 核心編排**——將 `L2257-2343`（`parse_manifest_dict` 與 `core` 模板資產）遷回 `test_metadata_config.py`，將 `L2345-2447`（環境租約與 `touch_env_last_used`）遷回 `test_packaging_env.py`，移除原混雜包裝方法。 |
| `test_packaging_installer.py:5329` (`L598-1310`) | `test_packaging_installer_engine_and_update_checker` | `[T-01]`, `[T-02]` | **`Keep` + 純化**：保留為 `OfflinePackageEngine` 端到端主流程測試；刪除 `_run_clean_env_update_checker_checks` 中 `can_make_sym = False` 死分支（`L326-346, 895`），改用統一記憶體 `_build_module_zip_bytes` 與引擎工廠夾具。 |
| `test_packaging_installer.py:5335` (`L1339-1842`) | `test_boundary_hardening_and_tx_recovery` | `[T-02]` | **`Split-Relocate` + `Method-Merge`**：將 `L1346-1399`（`ConfigStore` / `SnapshotVault`）遷回 `test_metadata_config.py`、`L1402-1432`（`ContributesAggregator`）遷回 `test_metadata_contributes.py`、`L1436-1446` 遷回 `test_packaging_env.py`；保留 `L1450-1842`（加密／壓縮炸彈 Zip、SSRF 重導向、`file://` UNC 攔截、`restore` 回溯與鏡像索引回滾）並補齊 `>5` 跳重導向、HTTPS 降級、FIFO／`ZIP_STORED` 異常負向測試（`[T-06]`）。 |
| `test_packaging_installer.py:5341` (`L1875-2245`) | `test_build_packages_and_error_passthrough` | `[T-02]` | **`Split-Relocate` + `Keep`**：將 `L1882-1904` 遷回 `test_metadata_config.py`、`L1906-1934` 遷回 `test_metadata_contributes.py`、`L2008-2049` 遷回 `test_packaging_env.py`；保留 `@build` 版本擇優、源碼動態打包、行程佔用目錄下大小寫改名與離線鏡像還原。 |
| `test_packaging_installer.py:5347` (`L382-595`) | `test_locked_workspace_dirs_snapshot_and_tx_rollback` | `[T-02]` | **`Keep`**：保留真實子行程佔用 `cwd` 與模擬目錄鎖定下之就地交易回滾驗證，改用共用引擎建置輔助函式。 |
| `test_packaging_installer.py:5350` (`L2450-2509`) | `test_migration_rollback_storage_local` | 無 | **`Keep`**：精確涵蓋 `migration_rollback_scope` 對 `storage.local` SQLite WAL/SHM 與 `0o600` 權限還原。 |
| `test_packaging_installer.py:5353` (`L2514-2617`) | `test_deployer_backup_preservation_and_root_mode_safety` | `[T-02]` | **`Method-Merge`**：將 `L2525-2536` 自訂 `cache_dir` 租約檢查遷回 `test_packaging_env.py`；其餘就地備份懸空連結攔截與共置根目錄 `0o755` 權限保護併入 `deployer` 測試組。 |
| `test_packaging_installer.py:5356` (`L2627-2778`) | `test_remove_rollback_uri_override_and_vo_schema` | `[T-02]` | **`Split-Relocate` + `Method-Merge`**：將 `L2639-2671` 遷回 `test_metadata_config.py`、`L2673-2715` 遷回 `test_metadata_contributes.py`；剩餘 `L2716-2778`（3 段版號跳過 `yanked` 與 `remove(CLEAN)` 回滾 `storage.local`）併入引擎移除／回滾測試。 |
| `test_packaging_installer.py:5361` (`L2783-4467`) | `test_sidecar_tx_http_sha_snapshot_fp_locales_and_env_locks` | `[T-02]`, `[T-05]` | **`Split-Relocate` + 拆解重組**：拆解 1,685L 大雜燴巨獸——將 `SnapshotVault`／`ConfigStore`／Schema 段落遷回 `test_metadata_config.py`，將 ReDoS／`locales`／`spaces`／循環 `$ref` 段落遷回 `test_metadata_contributes.py`（消除跨測試私有匯入 `_UniqueRulesPoint`），將跨群組租約隔離遷回 `test_packaging_env.py`；剩餘純 `installer` 案例（`.accepted_sha256` 側車回滾與還原、HTTP 缺 SHA-256 Fail-Closed、離線 `pruned` 範圍求解、`syncbuild` 最新 mtime 同步、移除共置 `.venv` 縮減重建）以統一 HTTP 伺服器（補齊 `join()` 與 `try` 保護）收斂為內聚方法。 |
| `test_packaging_installer.py:5367` (`L4524-4647`) | `test_remove_isolation_venv_group_case_and_dir_lease` | `[T-02]`, `[T-05]` | **`Split-Relocate` + `Method-Merge`**：改用 `self.temp_dir` 取代裸 `TemporaryDirectory`；`L4526-4532` 保留群組前綴檢查遷回 `test_metadata_config.py`，`L4618-4647` 租約阻擋刪除遷回 `test_packaging_env.py`，`L4535-4616` 獨立損毀 `.venv` 隔離移除與 `L4395-4461` 共置縮減移除合併去重。 |
| `test_packaging_installer.py:5371` (`L4650-4771`) | `test_snapshot_sole_prev_copy_and_tx_local_fallback` | `[T-02]` | **`Split-Relocate` + `Keep`**：`L4650-4676`（`SnapshotVault` `.tmp_prev_config_*`）遷回 `test_metadata_config.py`；保留 `L4679-4771`（快照還原失敗時 `tx_guard` 保底還原 `config.local`）。 |
| `test_packaging_installer.py:5374` (`L5049-5096`) | `test_deployer_precompiles_dual_opt_bytecode_quietly` | 無 | **`Keep`**：完整驗證雙階 `.pyc` 靜默預編譯與最終 `co_filename` 綁定。 |
| `test_packaging_installer.py:5377` (`L5099-5218`) | `test_deployer_staging_rename_lock_retry_and_inplace_fallback` | 無 | **`Keep`**：涵蓋暫態鎖重試、持久化句柄鎖就地同步與非鎖權限錯誤回滾（隨 `F-07` 同步更新 `robust_rmtree_nofollow` mock 目標）。 |
| `test_packaging_installer.py:5380` (`L5221-5318`) | `test_update_checker_throttled_cache_prunes_stale_candidates_and_drift` | 無 | **`Keep`**：精確驗證節流期快取自動剔除已升級模組與已消除之啟動器漂移。 |
| `test_packaging_installer.py:5385` (`L4773-4979`) | `test_update_checker_versioning_and_restore_installed_at` | `[T-02]` | **`Split-Relocate` + `Keep`**：保留 `UpdateChecker` 同主版／`core@build` 豁免／方向性版號漂移與 `restore()` 保留 `installed_at`；將 `L4958-4978` `ConfigStore.detect_installed_module_drift()` 遷回 `test_metadata_config.py`，並刪除 `L4982-4983` 重複匯入。 |
| `test_packaging_installer.py:5389` (`L4987-5044`) | `test_dag_convergence_solver` | `[T-06]` | **`Keep` + 擴充負向**：保留拓撲排序驗證（隨 `F-05` 改呼純函式求解器），並增補 `_MAX_SOLVER_STEPS` 與 `_MAX_RECONCILE_ROUNDS` 超限拋出 `DEPENDENCY_CONFLICT` 負向案例。 |
| `test_packaging_installer.py:5393` (`L5393-5466`) | `test_installer_provider_and_deployer_symlink_guards` | 無 | **`Keep`**：完整涵蓋 `@requires(TestRequirement.SYMLINK)` 下 `ProviderClient`、`UpdateChecker` 與 `AtomicPackageDeployer` 符號連結防穿透。 |
| `test_unplug.py:884-885` | `test_top_down_15_stage_physical_unplug` | 無 | **`Keep`**：同步將 `L295` 更新為 `env_resolve_manifest_specs((mf,))`。 |
| `test_launcher_audit.py:145-223`（共 7 方法） | `test_launcher_pure_stdlib_imports`、`test_launcher_globals_and_top_level_import_discipline`、`test_launcher_no_unused_private_symbols`、`test_launcher_runtime_type_hints_and_self_attrs`、`test_launcher_and_bootstrap_py311_fstring_compat`、`test_launcher_and_core_default_urls_sync`、`test_launcher_audit_guards_reject_violations` | `[T-06]` | **`Keep`（7 方法全數保留）+ 擴充 `scripts/` 守門**：將 `scripts/bootstrap_cabin.py` 與 `scripts/ci_release_pipeline.py` 納入純標準庫匯入與 Python 3.11 f-string 檢查；另新增根腳本單元測試覆蓋 `bootstrap_cabin` 失敗回滾 `yscb.config.json`（防禦 `F-03`）與 `ci_release_pipeline` 之 `~=`／預發行約束求解、不可變發行欄位防竄改與級聯扣留（防禦 `F-04`）。 |
| `test_surface_cli_e2e_launcher.py:964-965` (`L155-955`) | `test_yscb_e2e_lifecycle` | `[T-02]`, `[T-03]`, `[T-06]` | **`Merge` + 階段化補強**：刪除 88 個未使用匯入與死變數 `top_sp`；將 `_verify_yscb_e2e_lifecycle` 拆為具名階段輔助函式與 `subTest`；增補 `BOOTSTRAP_PROTOCOL_VERSION` 不符（`rc=2`）、非人類無 `--allow-bootstrap-mutation` 攔截（`rc=4`）、`--json` 懶驗證自動 `restore` 零 `stdout` 污染、以及 `self-update` 無 `main()` AST 結構攔截負向 E2E 案例。 |

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. **生產程式碼（18 檔，13,441 實體行）**：`core.packaging` 整體六域單向依賴、三層鎖序（`DN-07`）與跨平台 Windows / `virtiofs` 原子部署防線（`DN-03`、`DN-04`）架構穩健且零工單註解污染（`D5` 追蹤碼 `Pass`）；共檢出 **`P0`：4 項、`P1`：11 項、`P2`：3 項**。其中 4 項 `P0` 均為實質資源／正確性／正交職責缺陷：(`F-01`) `yscb.py` 於 `HTTPError` 與重導向攔截路徑漏關 Socket 句柄且 URL 漏驗內嵌帳密；(`F-02`) `installer/models.py` 混雜純 DTO、JSON 編解碼與 425L 底層 `O_NOFOLLOW` Zip 串流安全引擎三大正交軸；(`F-03`) `scripts/bootstrap_cabin.py` 於子命令非零 `rc` 提早返回時繞過回滾、永久截斷 `yscb.config.json`；(`F-04`) `scripts/ci_release_pipeline.py` 自建 `SemVer4` 與 `_CLAUSE_RE` 遇合法 `~=` 約束或預發行版號即崩潰。
  2. **測試程式碼（5 檔，8,012 實體行，處置統計：`Keep: 3`、`Merge: 2`、`Delete: 0`）**：斷言真實度高（零目標受測物 Mock），主要結構債集中於 `test_packaging_installer.py`（5,466L）——約 36%（~1,950L）為越界塞入之 `metadata.config`、`metadata.contributes` 與 `packaging.env` 案例，並含 `can_make_sym = False` 永假死分支與多套重複夾具；`test_surface_cli_e2e_launcher.py` 含 88 個分拆殘留死匯入；且根目錄 `scripts/ci_release_pipeline.py`（832L）與 `scripts/bootstrap_cabin.py`（491L）存在行為單元測試 **0% 覆蓋缺口**。
- **後續建議（選填）**：
  - 建議銜接 **`aw.batch`**（或分階段 **`code.full`**）執行收斂交付：
    1. **子計畫 A（根啟動器 `yscb.py` 與 `scripts/` 正確性修復 + 根腳本測試補齊）**：優先修復 `F-01`、`F-03`、`F-04`、`F-09`、`F-15`，擴充 `test_launcher_audit.py` 與 `test_surface_cli_e2e_launcher.py`（清除 88 死匯入並補齊啟動器／`scripts/` 正負向測試）。
    2. **子計畫 B（`core.packaging` `Mode A` 正交拆檔、無殼收斂與同構聚合）**：執行 `F-02`（抽離 `installer/zip_guard.py`）、`F-05`–`F-08`（清除 `DependencySolver`、`ImmutableVenvPool` 靜態轉發殼與三層 `*_robust_rmtree` 並依 `§2.3` 清單一次性同步更新全倉呼叫端）、以及 `F-10`–`F-14`、`F-16`–`F-18`。
    3. **子計畫 C（`test_packaging_installer.py` 1:1 子系統歸位與純化）**：依 `§2.5`–`§2.6` 映射表將越界案例無損遷回 `test_metadata_config.py`、`test_metadata_contributes.py` 與 `test_packaging_env.py`，統一記憶體 Zip 與 HTTP 測試夾具並補齊 `T-06` 負向邊界，通過 `python yscb.py dev check core --strict` 與 `python yscb.py dev test core -j 2` 零殘留驗收。

- [x] 確認開發者對調研結論與後續方向之拍板
