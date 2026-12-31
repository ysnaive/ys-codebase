---
doc_type: "coding.reference"
status: "active"
source_paths:
  - "yscb.py"
  - "yscb/source/core/configurable/config.project.json.tmpl"
  - "yscb/source/core/core/foundation/errors.py"
  - "yscb/source/core/core/foundation/primitives.py"
  - "yscb/source/core/core/filesystem/vfs/mount.py"
  - "yscb/source/core/core/metadata/contributes/workspace_builtins.py"
  - "yscb/source/core/core/surface/cli/parser.py"
  - "yscb/source/core/core/surface/cli/entrypoint.py"
  - "yscb/source/core/core/surface/bootstrap/system_module.py"
  - "yscb/source/core/core/surface/bootstrap/system_groups.py"
  - "yscb/source/core/core/surface/bootstrap/system_pkg_ops.py"
  - "yscb/source/core/core/surface/sdk/__init__.py"
  - "yscb/source/core/core/surface/sdk/advanced/__init__.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./guide.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-31"
---

# `core` 精確規格查表 (`reference`)

本文件集中提供 `core` 微內核與啟動器 `yscb.py` 之精確查表規格（CLI、組態、環境變數、語意協議、擴充點、錯誤碼與公開 SDK）。行為語意與 Bug 判準見 [spec.md](./spec.md)；操作指南見 [guide.md](./guide.md)。

---

## 1. 全域 CLI 旗標與退出碼

### 1.1 全域保留旗標

| 旗標 | 適用層 | 行為摘要 |
| :--- | :---: | :--- |
| `-h`, `--help` | 全部 | 零匯入輸出指令說明並以退出碼 `0` 結束 |
| `--json` | 全部 | `stdout` 僅輸出單一嚴格 JSON（`TaskOutcome`），抑制人類排版與更新提示 |
| `--cold` | 微內核 | 強制本地冷啟動派發，略過常駐 Daemon |
| `--approve=<token>` | 微內核 | 消費 8 碼單次確認權杖授權單次 `GATED` 任務（禁止用於 `CRITICAL`） |
| `--host-dir=<path>` | 啟動器 | 顯式覆寫工作區宿主目錄（預設為 `yscb.py` 所在目錄） |
| `--profile` | 微內核 | 於 `stderr` 輸出跨進程階層耗時瀑布樹 |
| `--profile-mem` | 微內核 | 啟用 `tracemalloc` 並於 `stderr` 輸出耗時與記憶體瀑布樹 |

### 1.2 CLI 退出碼映射

| 退出碼 | 對應狀態／`ErrorCode` |
| :---: | :--- |
| `0` | 成功完成或 `-h`/`--help` 輸出完成 |
| `1` | 一般或業務錯誤（除下表顯式映射以外之所有錯誤碼） |
| `2` | `CODEC_VALIDATION_FAILED`（參數、選項互斥或編解碼驗證失敗） |
| `3` | `TASK_NOT_FOUND`（未知指令或任務不存在） |
| `4` | `SECURITY_GATED`、`ACCESS_DENIED`、`TTY_REQUIRED`（安全守門、權限或 TTY 阻斷） |
| `124` | `TASK_TIMEOUT`（任務、鎖等待或子進程逾時） |
| `130` | `TASK_CANCELLED`（收到取消訊號或協作取消） |

---

## 2. 啟動器與內建 CLI 指令清冊

### 2.1 純標準庫啟動器原語（`yscb.py`）

| 指令與選項 | 說明 |
| :--- | :--- |
| `yscb init [--provider=<url_or_path>] [--yscb-root=<rel>] [--offline] [--fix] [--ignore-sha256] [--allow-bootstrap-mutation]` | 初始化或修復 `yscb.config.json` 並物化 `.modules/core`（預設 `DEFAULT_PROVIDER_URL = "https://dl.ysnaive.com/yscb"`；非人類環境 `--fix` 須帶 `--allow-bootstrap-mutation`） |
| `yscb self-update [--url=<url_or_path>] [--sha256=<hex>] [--offline] [--ignore-sha256] [--allow-bootstrap-mutation]` | 經獨立自更新來源（預設 `DEFAULT_SELF_UPDATE_URL = "https://dl.ysnaive.com/yscb/yscb.py"`）校驗 SHA-256 與 Python AST 後原子更新 `yscb.py`（非人類環境須帶 `--allow-bootstrap-mutation`） |

### 2.2 內建微內核指令（`CoreSystemModule`）

| 指令／群組 | 子命令與主要選項 | `SecurityTier` | `DispatchMode` |
| :--- | :--- | :---: | :---: |
| **`status`** | `status` | `SAFE` | `COLD_ONLY` |
| **`doctor`** | `doctor [--remote] [--strict]` | `SAFE` | `HYBRID` |
| **`list`** | `list [--remote]` | `SAFE` | `HYBRID` |
| **`reload`** | `reload` | `CONDITIONAL` | `COLD_ONLY` |
| **`install`** | `install <spec...> [--provider=<p>] [-f\|--force] [--offline] [--ignore-sha256]` | `GATED` | `COLD_ONLY` |
| **`update`** | `update [module...] [--provider=<p>] [--offline] [--ignore-sha256]` | `GATED` | `COLD_ONLY` |
| **`remove`** (`rm`) | `remove <module...> [--clean] [-f\|--force]` | `GATED` | `COLD_ONLY` |
| **`restore`** | `restore [--provider=<p>] [-f\|--force] [--offline] [--ignore-sha256]` | `GATED`（內建 `core.restore_default` 放行無高危旗標之 `restore` / `restore --offline`） | `COLD_ONLY` |
| **`purge`** | `purge <module...> [-f\|--force]` | **`CRITICAL`** | `COLD_ONLY` |
| **`rollback`** | `rollback [snapshot-id]` | **`CRITICAL`** | `COLD_ONLY` |
| **`daemon`** | `status` | `SAFE` | `COLD_ONLY` |
| | `start [-t\|--ttl <sec>] [--console \| -d\|--detach]`、`stop [--force]`、`reload [modules...]` | `CONDITIONAL` | `COLD_ONLY` |
| **`config`** | `list [module]`、`get <module> <key>`、`inspect <module>` | `SAFE` | `HYBRID` |
| | `set <module> <key> <value> [--local]`、`unset <module> <key> [--local]`、`reload` | `CONDITIONAL` | `HYBRID` |
| **`schema`** | `inspect <module>` | `SAFE` | `HYBRID` |
| **`contributes`** | `list [module]`、`check [--strict\|--no-strict]`、`inspect <module> [--provenance]` | `SAFE` | `HYBRID` |
| **`uri`** | `list`、`resolve <uri>`、`to-uri <path>`、`check` | `SAFE` | `HYBRID` |
| **`file-lock`** | `status [path]` | `SAFE` | `HYBRID` |
| | `sync`、`lock <path>` | `CONDITIONAL` | `HYBRID` |
| | `unlock <path>` | `GATED` | `HYBRID` |
| **`fs`** | `spaces [--owner=<mod>]`、`match <space-id> <target>`、`ls <space-id> [--pattern=<glob>]`、`hash <space-id> <rel-path>`、`status [space-id]`、`diff <space-id> [--consumer=<id>]`、`ack-cursor` | `SAFE` | `HYBRID` |
| | `scan [space-id] [-f\|--force]` | `CONDITIONAL` | `HYBRID` |
| | `clean [space-id] [--consumer=<id>]` | `CONDITIONAL` | `COLD_ONLY` |
| **`gitignore`** | `status` | `SAFE` | `HYBRID` |
| | `sync` | `CONDITIONAL` | `HYBRID` |
| **`env`** | `list`、`check [module] [--deep]` | `SAFE` | `HYBRID` |
| | `repair <module> [--offline]`、`gc [--all]` | `CONDITIONAL` | `COLD_ONLY` |

---

## 3. 2×2 組態矩陣與 `core` 組態鍵

### 3.1 2×2 組態檔落點

| 層級 | 團隊版控（Git Tracked） | 本機個人（Git Ignored） |
| :--- | :--- | :--- |
| **全域宿主** | `{host_dir}/yscb.config.json`（`yscb_root`、`default_provider`、`installed_modules`） | `{host_dir}/yscb.config.local.json`（本機覆寫設定） |
| **模組層級** | `{yscb_root}/config/<mod>/config.project.json` | `{yscb_root}/config.local/<mod>/config.local.json`（本機覆寫與私密憑證） |

### 3.2 `core` 主要組態鍵（`config/core/config.project.json` 與 `config.local/core/config.local.json`）

| 組態鍵 | 預設值 | 說明 |
| :--- | :--- | :--- |
| `project_root` | `"./"`（範本） | 對應 `project://` 實體根目錄（相對 `host_dir` 或絕對路徑）；缺席時 `project://` 報 `URI_UNDEFINED` |
| `locale` | `["zh", "en"]` | 顯式多語系回退鏈（無隱式父語系猜測） |
| `idle_timeout_sec` | `600.0`（範本與程式預設） | 常駐 Daemon 無外部活動後之自動休眠秒數 |
| `env_verify_interval_sec` | `21600`（6 小時） | `yscb.py` 雙觸發懶驗證週期重驗秒數（`0` 每次深檢、`-1` 僅保留異動即時檢） |
| `auto_restore_on_drift` | `true` | `yscb.py` 偵測模組／`.venv` 漂移時是否自動委派 `core restore` 自癒（受 Fail-Closed 約束） |
| `observability.enabled` | `true` | 是否啟用 3+1 JSONL 飛行日誌 |
| `observability.max_bytes_per_file` | `5242880`（5 MiB） | 單一飛行日誌輪替大小上限 |
| `observability.max_history_files` | `3` | 每種日誌保留歷史檔數 |
| `observability.retention_days` | `7` | 飛行日誌保留天數 |
| `observability.max_daemon_files` | `10` | Daemon 場次日誌最大保留檔數 |
| `observability.slow_threshold_ms` | `1000.0` | 慢查詢／慢任務記錄門檻（毫秒） |
| `vfs_access.extra_writable_schemes` | `{}`（範本含 `dev`） | 授予指定模組額外寫入權之 Scheme 映射（不含 `config.local`/`cache`/`storage.local`） |
| `vfs_access.readonly_tunnel_modules` | `[]`（範本含 `["dev"]`） | 允許透過授權通道暫時解鎖並寫入 `/readonly` 檔案之模組清單 |
| `security.allow_noninteractive_approve` | `true` | 是否允許 `AGENT`/`NON_TTY` 使用兩段式 `--approve=<token>` |
| `security.ci_approve_gated` | `false` | `CI_PIPELINE` 下是否自動放行 `GATED`（優先於 `YSCB_CI_APPROVE_GATED`） |
| `security.allow_contributed_gated_rules` | `true` | 是否啟用已安裝模組透過 `gated_allow_rules` 貢獻之 `GATED` 白名單 |
| `security.gated_allow_patterns` | `[]` | 針對正規化 CLI 命令字串執行 `re.fullmatch` 之 `GATED` 正則白名單（永不作用於 `CRITICAL`） |
| `security.agent_env_prefixes` | `[]` | 擴充辨識 AI Agent Session 之額外環境變數前綴清單 |

---

## 4. 公開環境變數白名單（`PUBLIC_ENV_ALLOWLIST`）

以下 11 項 `YSCB_*` 環境變數為啟動早期可覆寫之公開開關（統一經 `read_public_env_value` 讀取）；前導底線 `_YSCB_*` 屬內核私有變數，外部注入一律遭環境消毒層剔除。

| 環境變數 | 用途摘要 |
| :--- | :--- |
| `YSCB_NO_DAEMON` | 設為真值時停用常駐 Daemon 熱派發，強制冷啟動 |
| `YSCB_FORCE_DAEMON` | 設為真值時覆寫 `spawn_probe.json` 沙盒熔斷，強制允許 `auto_spawn` |
| `YSCB_LOG_LEVEL` | 覆寫內核結構化日誌輸出等級 |
| `YSCB_NO_UPDATE_CHECK` | 設為真值時停用 CLI 12 小時節流更新漂移提示 |
| `YSCB_LOCALE` | 覆寫語系優先級 |
| `YSCB_OFFLINE` | 設為真值時強制純離線模式（套件安裝與 `.venv` 建置皆附 `--no-index`） |
| `YSCB_CALLER_MODE` | 顯式收緊呼叫端模式（`agent` / `ci` / `non_tty` / `human`；活躍 Agent 禁止降級為 `human`/`ci`） |
| `YSCB_CI_APPROVE_GATED` | `CI_PIPELINE` 下無顯式 `security.ci_approve_gated` 組態時之回退開關 |
| `YSCB_PROFILE_MEM` | 設為真值時啟用跨進程 `tracemalloc` 記憶體追蹤 |
| `YSCB_TEST_SANDBOX` | 標記測試沙盒環境（預設靜音飛行日誌與更新提示） |
| `YSCB_AGENT_MODEL` | 供外掛與記錄層讀取之 Agent 模型標籤 |

---

## 5. Scheme B 14 組標準語意協議能力矩陣

`build_standard_mount_rules` 註冊 14 組內建協議（其中 5 組內核／私密協議對非 `core` 呼叫端隱藏於 `uri list`：`yscb://`、`config.local://`、`module.mirror://`、`snapshot://`、`yscb.venv://`）。

| 協議 Token | 預設物理路徑 | `R` | `W` | `P` | `G` | `E` | `Phys` | 一般業務模組寫入權（`ScopedVfs`） |
| :--- | :--- | :-: | :-: | :-: | :-: | :-: | :---: | :--- |
| `yscb://` | `{yscb_root}` | Y | N | Y | Y | Y | Y | 唯讀（非 `core` 讀黑名單） |
| `yscb.host://` | `{host_dir}` | Y | N | Y | Y | Y | Y | 唯讀（封鎖 `yscb.config.local.json`） |
| `project://` | `config.project_root` | Y | Y | Y | Y | Y | Y | 允許（受 `/readonly` 與覆蓋掛載約束） |
| `module://` | `yscb://.modules/` | Y | N | Y | N | Y | Y | 唯讀（僅 `KernelVfs` 可寫） |
| `module.source://` | `yscb://source/` | Y | Y | Y | Y | Y | Y | 預設唯讀（經 `vfs_access` 授權可寫） |
| `module.build://` | `yscb://.build/` | Y | Y | N | N | Y | Y | 預設唯讀（經 `vfs_access` 授權可寫） |
| `module.mirror://` | `yscb://.mirror/` | Y | N | Y | N | Y | Y | 唯讀（非 `core` 讀黑名單） |
| `config://` | `yscb://config/` | Y | Y | Y | Y | Y | Y | 預設唯讀（非 `core` 永不可寫 `config://core/`） |
| `config.local://` | `yscb://config.local/` | Y | Y | Y | N | Y | Y | 僅自身 `@/` 可寫（強制私密權限） |
| `cache://` | `yscb://.cache/` | Y | Y | **N** | N | Y | Y | 僅自身 `@/` 可寫 |
| `storage://` | `yscb://storage/` | Y | Y | Y | **Y** | Y | Y | 預設僅自身 `@/` 可寫（非 `core` 永不可寫 `storage://core/`） |
| `storage.local://` | `yscb://storage.local/` | Y | Y | **Y** | **N** | Y | Y | 僅自身 `@/` 可寫（SQLite / `BlobVault` 唯一合法落點） |
| `snapshot://` | `yscb://.snapshots/` | Y | N | Y | N | Y | Y | 唯讀（非 `core` 讀黑名單） |
| `yscb.venv://` | `yscb://.venv/` | Y | N | Y | N | Y | Y | 唯讀（非 `core` 讀黑名單） |

> 欄位縮寫：`R`=`READABLE`、`W`=`WRITABLE`、`P`=`PERSISTENT`、`G`=`GIT_TRACKED`、`E`=`ENUMERABLE`、`Phys`=`PHYSICAL_PATH`。

---

## 6. `core` 內建 Contributes 2.0 擴充點（5 項）

| 擴充點 | `MergeStrategy` | Payload 型別 | 職責與防線 |
| :--- | :---: | :--- | :--- |
| **`uri_schemes`** | `UNIQUE` | `dict[str, CoreUriSchemeContribution]` | 註冊模組自訂語意協議（如 `kdb.docs://`、`aw.plans://`）；禁止覆寫內建 14 協議與控制面保留路徑 |
| **`spaces`** | `BUCKET_BY_DONOR` | `dict[str, CoreSpaceContribution]` | 宣告邏輯檔案空間（含 `<owner>/gitignore`、`<owner>/readonly`）；禁止專案覆寫 `core/*` |
| **`locales`** | `BUCKET_BY_DONOR` | `dict[str, str]` | 註冊語系基準 `definition` 與各語言相對路徑；強制 `{placeholder}` 一致性檢查 |
| **`gated_allow_rules`** | `UNIQUE` | `dict[str, CoreGatedAllowRule]` | 註冊正規化 CLI 正則白名單（`pattern`、`description`、`enabled`）；專案 `config/core/contribute.json` 可設 `enabled: false` 停用，永不作用於 `CRITICAL` |
| **`health_checks`** | `BUCKET_BY_DONOR` | `dict[str, CoreHealthCheckContribution]` | 註冊模組純唯讀 `SAFE` 健檢探針供 `yscb doctor` 兩階段並發聚合（強制 `TaskId.module_id == donor_module`、`timeout_sec` 介於 `0.1..60.0`） |

---

## 7. 正規錯誤碼表（`ErrorCode` 33 項）

| 類別 | 錯誤碼（`ErrorCode` 值） |
| :--- | :--- |
| **派發與路由** | `task_not_found`（退出 `3`）、`exposure_denied`、`cold_dispatch_forbidden`、`daemon_unavailable`、`hot_mutation_forbidden` |
| **安全與權限** | `security_gated`（退出 `4`）、`tty_required`（退出 `4`）、`access_denied`（退出 `4`）、`readonly_violation` |
| **環路、鎖與取消** | `call_cycle_detected`、`event_cycle_detected`、`illegal_lock_reentrancy`、`task_cancelled`（退出 `130`）、`task_preempted`、`task_timeout`（退出 `124`） |
| **傳輸、編解碼與容錯** | `transport_lost`、`payload_too_large`、`codec_validation_failed`（退出 `2`）、`worker_crashed`、`module_degraded`、`teardown_error`、`business_failure` |
| **VFS、空間與儲存** | `uri_undefined`、`uri_cycle`、`space_cycle`、`space_not_found`、`storage_corrupt`、`schema_migration_error` |
| **組態、擴充與套件** | `config_invalid`、`contributes_invalid`、`dependency_conflict`、`package_integrity_error`、`env_build_failed` |

---

## 8. 兩層公開 SDK 門面速查（完全互斥）

| 門面模組 | 符號數 | 定位與核心匯出群組 |
| :--- | :---: | :--- |
| **`core.surface.sdk`** | **63** | **業務模組主入口**：宣告式 DSL（`Module`、`TaskGroup`、`ModuleEnv`、`@task`、`@on_event`、`@periodic`、`@on_migrate`、`Arg`、`Option`、`define_event`、`MigrationRequest`）、執行期契約（`TaskContext`［含受控 TTY I/O `tty_write`/`tty_read_line`/`tty_read_secret`］、`TaskOutcome`、`TaskRef`、`CORE_CONFIG_SET_REF`、`ConfigSetInput`、`ConfigSetOutput`、`HealthCheckInput`、`HealthCheckItem`、`HealthCheckResult`、`SpaceClient`、`SecurityTier`、`DispatchMode`、`ConcurrencyMode`、`ProcessResult`、`CancellationToken`、`ProgressEvent`、`HumanRenderable`、`ExitCodeProvider`、`Empty`）、6 組標準系統事件（`CONFIG_CHANGED_EVENT`、`MODULE_INSTALLED_EVENT`、`MODULE_REMOVING_EVENT`、`SPACE_REGISTRY_CHANGED_EVENT`、`SPACE_UPDATED_EVENT`、`WORKSPACE_RELOADED_EVENT` 與 Payload）、VFS／儲存／空間／擴充點與基礎工具（`ScopedVfs`［含原子 `write_stream` 與 `owner_only` `0o600`］、`ModuleDatabase`、`BlobVault`、`SchemaMigration`、`SpaceSpec`、`SpaceDiffBatch`、`SpaceFileEntry`、`SpaceStatusSnapshot`、`ExtensionPointSpec`、`ContribField`、`MergeStrategy`、`HostPath`、`SemanticUri`、`SpaceId`、`SpacePath`、`compile_dag`、`CompiledDag`、`DagNodeSpec`、`DagCycleError`、`secret_field`、`YscbError`、`ErrorCode`、`TaskCancelledException`、`EventMetadata`） |
| **`core.surface.sdk.advanced`** | **46** | **外部宿主、嵌入式測試與進階診斷**：客戶端與記憶體測試（`YscbClient`、`InMemoryModule`、`ClientRoutingPolicy`、`ExecutionPriority`、`TaskMetadata`、`YscbModule`、`format_output`、`lookup_compiled_module_contracts`、IoC 工廠註冊函式與 `SdkCoreSessionHandle`）、剖析與可觀測性（`Profiler`、`ProfilerSession`、`NullProfiler`、`ProfilerNodeSnapshot`、`render_profiler_tree`、`StructuredLogger`、`LogLevel`、`LocaleCatalog`）、低階中繼、安全路徑與儲存契約（`is_stat_symlink_or_reparse`、`AggregatedContributes`、`ProvenanceGraph`、`SnapshotReader`、`WriteTransaction`、`StorageOpenOptions`、`ConsumerCursor`、`HashPolicy`、`VfsCapabilities`、`VfsStat`、`SemVer4`、`VersionConstraint`、`SnapshotGen`、`ModuleId`、`TaskId`、`EventId`、`ErrorDetail`、`JsonObject`、`JsonValue` 及 6 組 `*_EVENT_ID`） |
