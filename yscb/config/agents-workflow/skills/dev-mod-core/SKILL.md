---
name: dev-mod-core
description: 修改 yscb/source/core/ 前必讀：涵蓋核心微內核與 yscb.py 六域單向 DAG、設定開關與協同耦合、SemanticUri 雙參誤用、virtiofs 鎖重試與 WAL 防 SIGBUS、鎖序與事件/RPC 不變量、Honest-but-Buggy 與安全 Fail-Closed、dev 唯讀鎖及建置測試順序陷阱。觸發情境：編輯、重構、新增功能或除錯 yscb/source/core/ 與根目錄 yscb.py 源碼前。
---

# `core` 微內核開發防坑攔截手冊 (`dev-mod-core`)

修改 `yscb/source/core/` 或根目錄 `yscb.py` 前，先核對以下六維度架構紅線與隱蔽陷阱，再按需查閱 `kdb.docs://core/`（嚴禁憑記憶猜測）。

## 1. 模式、組態與環境開關邊界

- **`CallerMode` 5 層防降級**：`YSCB_CALLER_MODE` 僅能收緊，嚴禁覆寫活躍 Agent 為 `human`/`ci`；辨識順序必為 **Agent 環境鍵（含 `security.agent_env_prefixes`）→ CI → `NON_TTY` → `HUMAN_TTY`**，優先於 `isatty()` 防 PTY 誤判。
- **組態與環境覆寫不變量**：`project_root` 缺席時 `project://` 必拋 `URI_UNDEFINED`（禁回退 `os.getcwd()`）；`locale` 採顯式鏈（禁父語系猜測）；`security.ci_approve_gated` 顯式設定優先於 `YSCB_CI_APPROVE_GATED`；`vfs_access` 不可跨模組授權 `config.local://`/`cache://`/`storage.local://` 或 `config://core/`、`storage://core/`；所有公開 `YSCB_*` 開關必須登記於 `PUBLIC_ENV_ALLOWLIST`（`_YSCB_*` 屬內核私有）。
- **冷熱派發與休眠開關**：`SelfMutationScope.MUTATES_CORE`（`install`/`update`/`rollback`）與 `MUTATES_MODULES` 維護任務必為 `COLD_ONLY`；`YSCB_FORCE_DAEMON=1` 覆寫 `spawn_probe.json` 熔斷（`REAP_THRESHOLD=2`）；`YSCB_TEST_SANDBOX=1` 預設靜音飛行日誌（除非 `_YSCB_FORCE_FLIGHT_LOGS`）；存在週期大於 `idle_timeout_sec` 之啟用定時任務時自動豁免 Idle TTL。

## 2. 協同演進與隱蔽耦合點

- **兩層 SDK 嚴格互斥**：`core.surface.sdk.__all__`（63，含 `HealthCheck*`）與 `core.surface.sdk.advanced.__all__`（45）交集必為空；`sdk/__init__.py` 與 `foundation/__init__.py` 之 `_LAZY_EXPORTS` 鍵必須與排序 `__all__` 100% 一致。
- **`yscb.py` ↔ `core` 協定同步**：`yscb.py` 之 `BOOTSTRAP_PROTOCOL_VERSION` 須對齊 `core/surface/cli/entrypoint.py` 之 `CORE_BOOTSTRAP_PROTOCOL_VERSION`；啟動器全域旗標（`_GLOBAL_LAUNCHER_FLAGS`）須對齊 `cli/parser.py` 之 `_GLOBAL_RESERVED_FLAGS`；`yscb.py` 雙觸發懶核驗印記（`env_verify_stamp.json`）與 Fail-Closed 自動還原必於 `--json` 保持 `stdout -> stderr` 純淨；`DEFAULT_SELF_UPDATE_URL` 與 `DEFAULT_PROVIDER_URL` 必須物理分離（`DN-02`）。
- **正規 CLI 字串化耦合**：`format_canonical_cli_command` 輸出格式直接受內建 `core.restore_default` 與下游 `gated_allow_rules`（如 `dev` 的 `dev.install_local_build`/`dev.release_dry_run`）正則匹配，改動會靜默破壞白名單。
- **雙層文檔同步**：異動 CLI、組態、`ErrorCode`（`_map_error_exit_code`）、14 協議、5 內建擴充點（含 `health_checks`）或公開 SDK 時，必同步更新 `docs/core/{spec,reference}.md` 與隨包 `yscb/source/core/README.md`。

## 3. 六域單向 DAG 與隔離紅線

跨領域協作採「消費端定義 Port、僅於 `core.surface.bootstrap` 轉接」，下層域**嚴禁**反向匯入上層域：

| 層級 | 禁止匯入與邊界理由 |
| :--- | :--- |
| `foundation` | 禁匯入任何上層域與第三方套件（100% Python 3.11+ 純標準庫；`core` 本體維持 Tier 0 `pip_dependencies: {}`） |
| `filesystem` | 禁匯入 `metadata`/`packaging`/`execution`/`surface`（域內限單向 `fs -> vfs -> storage -> space`） |
| `metadata` | 僅能依賴 `foundation` 與 `filesystem.fs`；禁匯入 `vfs`/`storage`/`space`/`packaging`/`execution`/`surface`（保無 `project_root` 離線運作） |
| `packaging` | 禁匯入 `execution`/`surface`（純靜態套件／環境引擎，不認識 `Task`/`Daemon`/`QUIESCE`） |
| `execution` | 禁匯入 `surface`；且 `execution.runtime` 禁匯入 `execution.daemon`（改注入 `DaemonSpawner` Port） |
| `yscb.py` | 禁任何第三方或 `core` 頂層匯入；`.modules/core` 缺失還原禁硬編碼版本或預設遠端 URL |

- **`Honest-but-Buggy` 紅線（`DN-01`）**：嚴禁覆寫全域 `builtins`/`importlib`/`threading` 鉤子或 `sys._getframe` 堆疊攔截；Tier 0 隔離維持 `sys.meta_path`（`_ScopedModuleFinder`）與 `yscb.<mod>.sdk` 直接依賴 DAG。

## 4. 鎖序、事件、RPC 與跨平台 (`virtiofs` / Windows) 陷阱

- **嚴格單向鎖序（`DN-07`）**：套件交易 `installer.lock -> tx_orchestrator.lock -> package_engine.lock`；`.venv` 池 `env_{hash16}.lock -> env_dir_{dirname}.lock -> env_build_{dirname}.lock`；執行期閘門 `_op_lock -> _cond`（持有 `_cond` 期間嚴禁阻塞檔案鎖或 `thread.join()`）。外部客戶端嚴禁獨佔探測 `daemon.lock`（僅搶 `spawn.lock` + `spawn_lease.json`）。
- **`virtiofs` / Windows 四防線（`DN-02`、`DN-03`、`DN-04`、`DN-11`）**：
  1. `AtomicPackageDeployer`：禁改裸 `os.replace`，必保 `_replace_dir_with_lock_retry` + `.yscb_probe` + `_inplace_atomic_sync_directory` 逐檔備份降級。
  2. `ModuleDatabase`：唯讀必保 `?mode=rw` + `PRAGMA query_only = ON`、POSIX `-shm` 清理與遷移後重開寫連線，防 `virtiofs`/FUSE `SIGBUS`；Windows UNC 正規化為四斜線 `file:////`。
  3. `ImmutableVenvPool`：無符號連結掛載預建實體 `lib64` 並降級 `symlinks=False`；強制 `--only-binary=:all:`。
  4. Windows 重解析點檢查僅攔截 `SYMLINK`（`0xA000000C`）與 `MOUNT_POINT`（`0xA0000003`），放行 OneDrive/WOF 雲端佔位。
- **事件／RPC／Worker／Daemon 四不變量（`DN-06`、`DN-08`、`DN-09`、`DN-10`）**：`TaskLocalOutbox.stage` 必自入站不可變 `base_lineage` 平行分支呼叫 `advance()`（禁原地覆寫，禁全域 `flush`）；`InboundCallHandler.on_call` 必先確認 `CALL_ACCEPTED` 再產生副作用（收單後斷線 Fail-Closed `TRANSPORT_LOST`，客戶端禁改刪 `daemon.json`）；Tier 1 `_YSCB_WORKER_AUTH_TOKEN` 僅走環境變數並首步彈出、`.wboot_*.json` 雙端 `finally` 刪除、崩潰僅隔離毒丸模組；`core` 異動時線上 Daemon 必 `DRAINING` 排空退出，禁原地 `importlib.reload`。

## 5. 靜默 API、儲存與安全 Fail-Closed 不變量

- **`SemanticUri(scheme, rel_path)` 雙參陷阱**：直接傳 `"project://foo"` 必拋 `ValueError`；解析字串一律用 `SemanticUri.parse("project://foo")`，已知雙段才用 `SemanticUri("project", "foo")`。
- **`SecurityTier` / `gated_allow_rules` Fail-Closed（`DN-05`）**：`yscb.config*.json`、`config{,.local}/core/config.*.json` 任一層 JSON 損毀、型別錯、正則無效或為符號連結，必清空全部白名單、關閉非互動／CI 審批並將 `HUMAN_TTY` 降級為 `NON_TTY`；`CRITICAL` 永不接受 `--approve`（傳入仍焚毀權杖並拒收）或任何白名單正則。
- **儲存與 Codec 護欄**：`ModuleDatabase`/`BlobVault` 僅允許落盤 `storage.local://@/`（禁 `GIT_TRACKED` 與暫態空間），SQLite `set_authorizer` 禁改 `_yscb_*`；`DataclassCodec` 禁 `typing.Any` 並須於熱卸載時呼叫 `evict_module_prefix`。
- **`dev` 唯讀鎖與產物防線**：`yscb/source/core/manifest.json` 受 `dev` 宣告之 `/readonly` 保護，嚴禁手改版號；嚴禁在 `yscb/source/core/` 提交自動生成契約檔（`tasks.index.json`/`config.schema.json`/`contributes/_schema.json`，防 `STALE_CONTRACT_ARTIFACT`）。

## 6. 建置、測試與發布編排順序

1. **靜態與單元驗證**（遵循 @{skill}("manual-yscb-dev")）：執行 `python yscb.py dev check core --strict` 與 `python yscb.py dev test core -j 2`（`virtiofs` 附 `-j 2` 降 stat/WAL 競態；沙盒啟用 `-W error::ResourceWarning`）。
2. **Track A 本地熱部署**：`python yscb.py dev build core` → `python yscb.py install core@build --force`（若改動跨模組共用 SDK／URI／擴充契約，須同步重測並原子切換受影響下游模組 `@build`）；`core` 換版後線上 Daemon 會排空退出並於下次自動重拉。
3. **Track B 正式升版**：走 `dev change add core` + `dev release core`（同步修改 `yscb.py` 時補 `--sync-launcher`）。

## 按需文檔導航（`kdb.docs://core/`）

- 外部預期、Bug 判準與精確查表：[spec.md](@{path}("kdb.docs://core/spec.md"))、[reference.md](@{path}("kdb.docs://core/reference.md"))、[guide.md](@{path}("kdb.docs://core/guide.md"))
- 防坑不變量（`DN-01`～`DN-11`）：[DESIGN_NOTES.md](@{path}("kdb.docs://core/DESIGN_NOTES.md"))
- 六大功能域內部設計：[foundation.md](@{path}("kdb.docs://core/foundation.md"))、[filesystem.md](@{path}("kdb.docs://core/filesystem.md"))、[metadata.md](@{path}("kdb.docs://core/metadata.md"))、[packaging.md](@{path}("kdb.docs://core/packaging.md"))、[execution.md](@{path}("kdb.docs://core/execution.md"))、[surface.md](@{path}("kdb.docs://core/surface.md"))
