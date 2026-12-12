# Core 2.0 跨對話與遠端異步開發交接快照 (`core_v2/handoff.md`)

> **最後更新**：`2026-12-12`
> **當前狀態**：**Wave 1.1 + Wave 1.2 全內核 6 大功能域 + 預封版深度審計修復（`2026_12_01_1238`）+ Agent-First 標註精簡（`2026_12_04_1640`）+ 雙輪標註後盲審修復（`2026_12_05_1120`、`2026_12_05_1738`）+ 本地複核與跨平台缺陷收斂（`2026_12_11_0528`）+ 模組公開 SDK 單向純淨拓樸引用與最終收尾補強（`2026_12_11_1048`）+ 下游對接前置修復（`2026_12_12_1015`：`@on_event(background_only=True)` 背景脫鉤派發與 `core.env.list` 同倉 `site_packages_uris`）+ `core_v2/yscb.py` + 18 份正式活規格已全數落地，正式就緒推進 Wave 1.3 (`dev 2.0`) / Wave 2 / Wave 3**
> **關聯總路線圖**：[ROADMAP.md](./ROADMAP.md)
> **關聯計畫**：[2026_12_12_1015_core_v2_downstream_readiness_fixes](../plans/2026_12_12_1015_core_v2_downstream_readiness_fixes/P07_walkthrough.md)（承接 [2026_12_11_1048](../plans/2026_12_11_1048_core_v2_module_sdk_and_final_hardening/P07_walkthrough.md) 等歷史封版計畫）
> **封存完整版基線 Tag**：`archive/core-v2-maximalist`（`9847b1a`）

---

## 1. 目前已完成基線（Wave 1.1 + Wave 1.2 微內核、預封版修復、下游 DX 解鎖與本地收斂）

* **內核與啟動器規模**：
  - `core_v2/source/core/core/` 共 **94 支 `.py`、`87,562 LOC`**（100% Python 3.11+ 標準庫、零第三方依賴、零 `Any`、零 `# type: ignore`、零模組／類別層可變預設狀態、Python 3.12 零 `SyntaxWarning`），另含 `core_v2/source/core/{manifest.json,configurable/config.project.json.tmpl,.yscbignore}` 真實元資料：
    - **Domain 1 `foundation/`**（7 檔，`9,313 LOC`）：`primitives`（值物件、嚴格線性 $O(|P|\cdot|S|)$ 雙指標／DP `compile_posix_glob_matcher`、`PUBLIC_ENV_ALLOWLIST` + 含 `HF_ENDPOINT`/`HF_HUB_OFFLINE` 之 `TOOLCHAIN_ENV_ALLOWLIST`、`safe_realpath`）、`errors`（33 碼）、`codec`（`DataclassCodec` 含可雜湊守衛／循環展開／深度餘裕、`secret_field` 與 `SchemaExporter`）、`observability`（`StructuredLogger`、側車鎖 `LogRotator`、`LocaleCatalog`）、`profiler`（ImTK 剖析器、執行緒安全引用計數 `MemoryTrackingGuard`、3+1 日誌與唯讀 `FlightLogRouter.config`、結構化 `redact_cli_args`）、`proc`（Job Object / Session+PGID、Windows `spawn_detached` 環境鍵大小寫去重、無鎖 `SignalWakeupGuard` 涵蓋 `SIGTERM`、`ManagedProcessTree` 雙向管道）。
    - **Domain 2 `filesystem/`**（21 檔，`14,809 LOC`）：`fs`（Win32 DACL Fail-Closed `ensure_private_dir`、磁碟根相對路徑攔截、Windows 唯讀覆寫前解除、`sync_tree_from_manifest`、`walk_nonsymlink_dir_tree(..., skip_non_utf8=...)`、`FileLock` 含 inode 驗證與降級共享鎖、`PollingDirectoryWatcher` 支援 `RLock` 與 Windows 純大小寫更名偵測）、`vfs`（15 協議、前綴快篩 `UriMountTable`、擁有者唯讀穿隧 `ReadonlyPolicy`、`ScopedVfs.*_through_readonly`、非 UTF-8 孤立代理 Fail-Closed 唯讀守門、大小寫僅異二階段更名與 `samefile` 放行、四維配額 `import_tree_dereferencing_symlinks`）、`storage`（SQLite WAL MVCC `ModuleDatabase` 含 UNC 四斜線唯讀 URI、`BlobVault`）、`space`（SQLite WAL `state.db` `SpaceRegistry` 含 Fail-Closed 擁有者穿隧與鎖定 POSIX glob `iter_files`、`SpaceScanner`、`GitignoreMaterializer`）。
    - **Domain 3 `metadata/`**（14 檔，`12,550 LOC`）：`config`（12 欄 `ModuleManifest` 含大小寫不敏感 `mod_` 保留前綴校驗、2×2 `ConfigStore` 含未錨定 `re.search` 靜態 ReDoS 分析器／詞法 UNC 同源守門／位置索引脫敏、`DeepInfiller`、保護唯一 `.tmp_prev_*` 活資料備份與 Windows 唯讀還原覆寫之 `SnapshotVault`）、`contributes`（`@dataclass` SSOT、`_schema.json`、5 大合併策略、`ProvenanceGraph`、含 Racy-Clean stat 簽章與詞法 UNC 守門之 `ContributesAggregator`）。
    - **Domain 4 `packaging/`**（14 檔，`10,477 LOC`）：`env`（不可變雜湊 `.venv` 池、單模組 `mod_<id>` 預設群組、分層 `hash -> dir -> build` 鎖序與非阻塞 `dir_lock` 防驅逐運行中環境、節流 GC）、`installer`（純離線 `OfflinePackageEngine` 含 `remove()` 僅驗證受影響共置群組、`AtomicPackageDeployer` 備份前置與執行位保留、`.config.local` 私有父目錄保護、獨立回滾句柄、SSRF/NAT64/詞法 UNC 與 `%3A` 磁碟 URI 防線、`UpdateChecker`）。
    - **Domain 5 `execution/`**（22 檔，`23,128 LOC`）：`event`、`lifecycle`、`rpc`、`runtime`（`yscb.<mod>.sdk` 模組公開 SDK 虛擬命名空間與直接依賴單向純契約 DAG 門禁、Tier 0/1 與冷探測透傳、宿主 `sys.modules["yscb"]` 零污染與反向依賴重載連動、受界快取 `is_trusted_core_filename`、Tier 0 槽位 ABA 防護、非持鎖 `on_init`/`on_shutdown` Hook、Worker `0o600`+`O_BINARY` `--boot-file` + `_YSCB_WORKER_AUTH_TOKEN` 引導、尊重 `FlightLogRouter.config` 慢門檻、`Tier0HostExitCoordinator`、`TaskContext.has_foreground_waiters()`、`SpaceClient.reset_cursor`、20ms Racy-Clean 熱服務快取、`CONTROL_RESUME` 重載）、`daemon`（Stream 1 日誌、`PeriodicTriggerLoop` 含 `.cache/daemon/periodic_state.json` UTC 持久化與長週期 Idle TTL 豁免、`DaemonStatusSnapshot.recent_background_errors` 脫敏環形緩衝與 `core_sig_cache`）。
    - **Domain 6 `surface/`**（15 檔，`17,278 LOC`）：雙層零反射 SDK 門面——主入口 `core.surface.sdk`（精確 **53 符號**）與進階子套件 `core.surface.sdk.advanced`（精確 **38 符號**，零交集）；`cli`（單調嚴格 `CallerMode` 防本機 Agent 偽造 `CI_PIPELINE`、Windows `SIGBREAK` 優雅取消與 `FlushConsoleInputBuffer` 防預輸入確認、單次 `--approve` 錯配即焚、`os.dup2` 斷管排空）；`bootstrap`（零冷建核 `_LazyCliKernelSession.try_fast_hot_invoke`、`ensure_installed_tasks_indices` Tier 0/1 跨模組 `yscb.<dep>.sdk` 編譯、`restore` 讀組態失敗 Fail-Closed 禁誤發 `MODULE_REMOVING`、`ModuleEnv` LIFO 關閉、`core.schema.inspect`、`core.space.reset_cursor`、`core.env.list` 現役標記與 `site_packages_dirs`、`core.daemon.status` 含 `recent_background_errors` 跨倉遮罩、跨工作區 `@/` 隔離遮罩）。
  - `core_v2/yscb.py`（**`5,088 LOC`**）：100% 純標準庫單檔自舉啟動器（支援 `.xchg`+inode 鎖、Windows 鎖檔原地逐檔原子同步與異常回滾、SSRF 鎖定下載與 `%3A` 磁碟 URI、本地離線來源失效回退已驗簽 `.mirror/core/`）。
* **18 份正式活規格（Active Living Specs）與驗證體系**：
  - 全數 18 份活規格與實碼維持 1:1 雙向對齊，通過潔淨室自足 `test_gate0`（零依賴 `../ys_codebase/`、涵蓋全核心零 `SyntaxWarning` 守門）與 15 階段物理拔除測試（`test_unplug.py`）；僅 [dev/dev.md](./sub_module_design/dev/dev.md) 維持 `Draft — Prototype Design`。
  - `core_v2/tests/`（共 12 檔、**`40,724 LOC`**）+ [verify_execution_live.py](./verify_execution_live.py)（`217 LOC`）：全 9 大驗證套件已通過 Linux Python 3.12 標準 `-B`／最佳化 `-O -B` 雙模實機全綠驗證（全程 `0 ResourceWarning`、`0 SyntaxWarning`；`2026_12_11_1048` 之 Windows 11 實機驗證由開發者標定免測結案）。
  - 待辦帳本誠實追蹤：已結案 `TODO-29`、`TODO-30`、`TODO-34`、`TODO-36`、`TODO-37`；`TODO-35` 維持開啟，待 Wave 1.3 `dev 2.0` 落地雙端閉環。
  - 潔淨室隔離護欄：`ys_codebase/source/*`（1.x 主線）全程零異動；本地工作樹既有之未提交 `.vscode/settings.json` 差異未納入任何 Core 2.0 計畫改動。

---

## 2. 本機拉取驗收指令（Local Acceptance Commands）

1. 拉取雲端同步倉變更：
   ```bash
   python yscb.py gdrive pull
   ```
2. 執行全內核 9 大套件實機驗證（標準模式與 `-O` 模式）：
   ```bash
   python -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite all
   python -O -B -W error::ResourceWarning core_v2/verify_execution_live.py --suite all
   ```

---

## 3. 下次對話建議入口（Pick Next）

1. **推進 Wave 1.3：`dev 2.0` 工具鏈設計定案與實作（主線首選）**：以 [dev/dev.md](./sub_module_design/dev/dev.md) 為起點，拍板 `dev build`（同步閉環 `TODO-35`）、`dev check 2.0` 與跨平台模組測試沙盒（含本地單元測試工作台 `TestBench`），落地 `core_v2/source/dev/`。
2. **推進 Wave 2：Tier 0 輕模組移植（`vscode-support` / `agents-workflow` / `gdrive-support`）**：基於已鎖定的 **53+38 雙層 SDK 門面**、`yscb.<mod>.sdk` 模組公開契約引用與已解鎖之 5 組下游 DX 能力，將三大 Tier 0 模組純 `Task` 化遷移至 `core_v2/source/`。
3. **排程跟進技術債與歸檔（選配）**：視需要推進 `TODO-32`（`yscb diag`）、`TODO-33`（Daemon 活體現場檢視）或封存已結案歷史計畫。
