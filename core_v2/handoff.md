# Core 2.0 跨對話與遠端異步開發交接快照 (`core_v2/handoff.md`)

> **最後更新**：`2026-12-13`
> **當前狀態**：**Wave 1.1 + Wave 1.2 全內核 6 大功能域 + 下游對接前置修復（`2026_12_12_1015`）+ 精簡骨架瘦身與 `Honest-but-Buggy` 威脅模型收斂重構（`2026_12_12_1032_core_v2_skeleton_slimming_umbrella` 全 4 刀完成）+ `core_v2/yscb.py` + 18 份正式活規格已全數落地，正式就緒推進 Wave 1.3 (`dev 2.0`) / Wave 2 / Wave 3**
> **關聯總路線圖**：[ROADMAP.md](./ROADMAP.md)
> **關聯計畫**：[2026_12_12_1032_core_v2_skeleton_slimming_umbrella](../plans/archived/2026/12/2026_12_12_1032_core_v2_skeleton_slimming_umbrella/umbrella_overview.md)（承接 [2026_12_12_1015](../plans/archived/2026/12/2026_12_12_1015_core_v2_downstream_readiness_fixes/P07_walkthrough.md) 等歷史計畫）
> **封存歷史基線 Tag**：`archive/core-v2-hardened`（`572ecb92`，瘦身前完整加固版）、`archive/core-v2-maximalist`（`9847b1a`）

---

## 1. 目前已完成基線（Wave 1.1 + Wave 1.2 微內核與 `Honest-but-Buggy` 精簡骨架）

* **威脅模型與內核規模（瘦身後實測）**：
  - 遵循 `AGENTS.md` §4 **`Honest-but-Buggy`** 基線（保留入口 Schema/型別校驗、基本路徑穿越／Zip Slip／`is_symlink()`、原子寫入、跨工作區與 `config.local://`/`storage.local://`/`/readonly` 隔離、SHA-256 與 `--approve=<token>`/`--allow-bootstrap-mutation` 守門；移除敵對多租戶黑魔法與過度防禦樣板）。
  - `core_v2/source/core/core/` 共 **94 支 `.py`、`81,970 LOC`**（100% Python 3.11+ 標準庫、零第三方依賴、零 `Any`、零 `# type: ignore`、零模組／類別層可變預設狀態、Python 3.12 零 `SyntaxWarning`），另含 `core_v2/source/core/{manifest.json,configurable/config.project.json.tmpl,.yscbignore}` 真實元資料：
    - **Domain 1 `foundation/`**（7 檔，`9,087 LOC`）：`primitives`（值物件、嚴格線性 $O(|P|\cdot|S|)$ `compile_posix_glob_matcher`、`PUBLIC_ENV_ALLOWLIST` + `TOOLCHAIN_ENV_ALLOWLIST`、`safe_realpath`）、`errors`（33 碼）、`codec`（`DataclassCodec`、`secret_field` 與 `SchemaExporter`）、`observability`（`StructuredLogger`、進程內鎖 + 原子重試 `LogRotator`、`LocaleCatalog`）、`profiler`（ImTK 剖析器、實例級 `MemoryTrackingGuard`、3+1 JSONL `FlightLogRouter`、結構化 `redact_cli_args`）、`proc`（Job Object / Session+PGID、`spawn_detached`、`SignalWakeupGuard`、`ManagedProcessTree` 雙向管道）。
    - **Domain 2 `filesystem/`**（21 檔，`14,044 LOC`）：`fs`（POSIX `0o700`/`0o600` `ensure_private_dir`、基本 `is_symlink_or_reparse`、原子寫入與單檔 `FileLock`、`PollingDirectoryWatcher`）、`vfs`（15 協議、前綴快篩 `UriMountTable`、擁有者唯讀穿隧 `ReadonlyPolicy`、`ScopedVfs.*_through_readonly`、`import_tree_dereferencing_symlinks`）、`storage`（SQLite WAL MVCC `ModuleDatabase`、`BlobVault`）、`space`（SQLite WAL `state.db` `SpaceRegistry`、`SpaceScanner`、`GitignoreMaterializer`）。
    - **Domain 3 `metadata/`**（14 檔，`11,224 LOC`）：`config`（12 欄 `ModuleManifest`、2×2 `ConfigStore` 含脫敏視圖 `get_module_redacted_dict`、`DeepInfiller`、`SnapshotVault`）、`contributes`（`@dataclass` SSOT、`_schema.json`、5 大合併策略、`ProvenanceGraph`、`ContributesAggregator`）。
    - **Domain 4 `packaging/`**（14 檔，`9,946 LOC`）：`env`（不可變雜湊 `.venv` 池、單模組 `mod_<id>` 預設群組、分層 `hash -> dir -> build` 鎖序、節流 GC）、`installer`（純離線 `OfflinePackageEngine`、`AtomicPackageDeployer`、`MigrationRollbackHandle`、HTTP/HTTPS + ZipSlip + SHA-256 `ProviderClient`、`UpdateChecker`）。
    - **Domain 5 `execution/`**（22 檔，`20,665 LOC`）：`event`（含 `@on_event(background_only=True)` 背景脫鉤派發）、`lifecycle`、`rpc`（全雙工多工訊框 + 斷線重連）、`runtime`（零 `sys._getframe` / 零全域 import monkey-patch 之 `_ScopedModuleFinder` + `yscb.<mod>.sdk` 模組公開 SDK 單向純淨 DAG、`PARALLEL`/`SERIALIZE`/`PREEMPT` + `PriorityHandle` + `SharedCancelGroup`、Step 5 `draining_exempt` 交接、`RuntimeDispatcher`、`HotWorkerPool`、`OneShotVenvHost`）、`daemon`（Stream 1 日誌、`PeriodicTriggerLoop`、`DaemonStatusSnapshot.recent_background_errors`、純記憶體內容 SHA-256 `core` 異動偵測 + 安全停機交由下次 `auto_spawn` 拉起新版）。
    - **Domain 6 `surface/`**（15 檔，`16,997 LOC`）：雙層零反射 SDK 門面——主入口 `core.surface.sdk`（精確 **53 符號**）與進階子套件 `core.surface.sdk.advanced`（精確 **38 符號**，零交集）；`cli`（`CliDispatcherPort`、`CliKernelSession`、`CallerMode`、`HelpRenderer`、`--approve=<token>`）；`bootstrap`（零冷建核 `_LazyCliKernelSession.try_fast_hot_invoke`、`WorkspaceKernel`、`CoreSystemModule` 含 `core.env.list` 同倉 `site_packages_uris` 與跨倉隔離遮罩）。
  - `core_v2/yscb.py`（**`2,235 LOC`**，由 `5,088 LOC` 精簡 **56%**）：100% 純標準庫超薄單檔自舉啟動器（單檔 `FileLock`、SHA-256 + ZipSlip 驗簽與本地 `.mirror/core/` 回退）。
* **18 份正式活規格（Active Living Specs）與驗證體系**：
  - 全數 18 份活規格與實碼維持 1:1 雙向對齊，通過潔淨室自足 `test_gate0`（零依賴 `../ys_codebase/`、涵蓋全核心零 `SyntaxWarning` 守門）與 15 階段物理拔除測試（`test_unplug.py`）；僅 [dev/dev.md](./sub_module_design/dev/dev.md) 維持 `Draft — Prototype Design`。
  - `core_v2/source/core/tests/`（已自舊 `core_v2/tests/` 全面拆細遷入 `dev.testing` 框架，含 113 支 `test_*` + 4 Auto-Contract = 117 支）+ [verify_repo_meta.py](./verify_repo_meta.py)（倉庫級 `yscb.py` stdlib 稽核與暫留活規格 1:1 對齊）：舊 `core_v2/tests/` 與 `verify_execution_live.py` 已於 `sub_05` 除役。
  - 待辦帳本誠實追蹤：已結案 `TODO-29`、`TODO-30`、`TODO-34`、`TODO-36`、`TODO-37`；`TODO-35` 與原 `module_slot.py` 跨模組匯入靜態檢查交由 Wave 1.3 `dev check 2.0` 承接。
  - 潔淨室隔離護欄：`ys_codebase/source/*`（1.x 主線）全程零異動；本地工作樹既有之未提交 `.vscode/settings.json` 差異未納入任何 Core 2.0 計畫改動。

---

## 2. 本機拉取驗收指令（Local Acceptance Commands）

1. 拉取雲端同步倉變更：
   ```bash
   python yscb.py gdrive pull
   ```
2. 執行 Core 2.0 自託管測試套件與倉庫級元稽核（舊 `verify_execution_live.py` 已除役）：
   ```bash
   python -B -W error::ResourceWarning core_v2/verify_repo_meta.py
   python yscb.py dev test core --all-scopes --no-check
   ```

---

## 3. 下次對話建議入口（Pick Next）

1. **推進 Wave 1.3：`dev 2.0` 工具鏈設計定案與實作（主線首選）**：以 [dev/dev.md](./sub_module_design/dev/dev.md) 為起點，拍板 `dev build`（同步閉環 `TODO-35`）、`dev check 2.0` 與跨平台模組測試沙盒（含本地單元測試工作台 `TestBench`），落地 `core_v2/source/dev/`。
2. **推進 Wave 2：Tier 0 輕模組移植（`vscode-support` / `agents-workflow` / `gdrive-support`）**：基於已鎖定的 **53+38 雙層 SDK 門面**、`yscb.<mod>.sdk` 模組公開契約引用與已解鎖之 5 組下游 DX 能力，將三大 Tier 0 模組純 `Task` 化遷移至 `core_v2/source/`。
3. **排程跟進技術債與歸檔（選配）**：視需要推進 `TODO-32`（`yscb diag`）、`TODO-33`（Daemon 活體現場檢視）或封存已結案歷史計畫。
