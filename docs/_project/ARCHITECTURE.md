---
doc_type: "coding.architecture"
status: "active"
source_paths:
  - "yscb/source/core/core/filesystem/vfs/mount.py"
  - "yscb/source/core/core/filesystem/vfs/scoped.py"
  - "yscb/source/core/core/filesystem/space/registry.py"
  - "yscb/source/core/core/metadata/config/matrix.py"
  - "yscb/source/core/core/metadata/contributes/workspace_builtins.py"
  - "yscb/source/core/core/execution/runtime/dispatcher.py"
  - "yscb/source/core/core/execution/daemon/service.py"
  - "yscb/source/core/core/surface/cli/approval.py"
  - "yscb/source/core/core/surface/cli/caller_mode.py"
related_docs:
  - "../README.md"
  - "./OVERVIEW.md"
  - "./CLI_SPECIFICATION.md"
  - "./GUIDE.md"
last_updated: "2026-12-30"
---

# YS-Codebase 2.0 宏觀系統架構與跨領域不變量 (`ARCHITECTURE`)

本文件統整貫穿全生態系的宏觀架構契約與安全不變量；各功能域細部機制見對應領域手冊（如 [`docs/core/README.md`](../core/README.md)）。

---

## 1. 六大正交功能域與單向依賴邊界

`core` 2.0 依正交變更軸線劃分為六大功能域，強制執行由上而下之單向依賴 DAG：

```mermaid
flowchart TD
    MOD["下游業務模組 (dev / ast / knowledge-db / agents-workflow* / vscode-support / gcp-support / gdrive-workspace)"]
    D6["Domain 6: surface/ (bootstrap -> cli -> sdk)"]
    D5["Domain 5: execution/ (daemon -> runtime -> lifecycle, event, rpc)"]
    D4["Domain 4: packaging/ (installer -> env)"]
    D3["Domain 3: metadata/ (contributes -> config)"]
    D2["Domain 2: filesystem/ (space -> storage -> vfs -> fs)"]
    D1["Domain 1: foundation/ (codec, observability, profiler, proc -> primitives, errors)"]

    MOD -- "唯一公開匯入邊界 (core.surface.sdk / sdk.advanced)" --> D6
    D6 --> D5
    D5 --> D4
    D4 --> D3
    D3 --> D2
    D2 --> D1
```

**跨功能域解耦不變量**：
1. **`filesystem` 純機制化**：`filesystem` 嚴禁匯入 `metadata`；`vfs` 與 `space` 僅接收建構子顯式注入之值物件（`MountRule`、`SpaceSpec`），`metadata` 僅依賴底層物理原語 `filesystem.fs`。
2. **`packaging` 純離線引擎化**：`packaging`（`env`、`installer`）嚴禁匯入 `execution`；線上 Daemon `QUIESCE` 讓位、事件通知與熱重載協調均收斂於上層內建系統任務。
3. **消費端定義 Port、組裝根負責轉接**：執行期契約與 Port 由 `execution.runtime` 定義，`surface.bootstrap` 負責將六域組裝為 `WorkspaceKernel`；`execution` 嚴禁反向匯入 `surface`。
4. **雙層執行與單點派發**：所有業務能力皆封裝為強型別 `Task[TIn, TOut]` 並唯一經由 `RuntimeDispatcher` 派發。Tier 0（純標準庫）於內核進程直接運行；Tier 1（含 `pip_dependencies`）於安裝期建置不可變雜湊 `.venv/<group>_<hash>/`，由執行期調度獨立隔離子進程，徹底消滅執行期動態 `pip` 與跨平台 `.pyd`/`.dll` 鎖檔。

---

## 2. 三層邏輯空間與 Scheme B 語意 VFS

### 2.1 三層邏輯空間（Logical Spaces）

邏輯檔案空間由 `SpaceRegistry` 透過單一 SQLite WAL `state.db` 進行規則編譯、目錄剪枝掃描與多消費者游標（`consumer_cursors`）增量追蹤，支援動態空間持久化與世代差異比對：

| 空間層級 | 命名格式 | 定義來源 | 範例 |
| :--- | :--- | :--- | :--- |
| **內建／模組宣告空間** | `<module>/<name>` | `core` 內建或各模組 `contributes/core.json` 的 `spaces` 欄位 | `core/workspace`、`knowledge-db/docs`、`agents-workflow/plans`、`dev/readonly` |
| **專案宣告空間** | `project/<name>` | 專案組態 `config://core/contribute.json` 的 `spaces` 欄位 | `project/module_source`（涵蓋 `module.source://`） |
| **同名自動聚合空間** | `/<name>` | 引擎自動聯集所有擁有者下同名之 `<owner>/<name>` 空間 | `/docs`、`/plans`、`/readonly`、`/gitignore`、`/workspace` |

### 2.2 Scheme B 語意 VFS 與跨模組隔離

所有檔案存取必須透過 `SemanticUri` 與綁定模組身分之 `ScopedVfs`，禁止下游模組拼接裸宿主路徑：

- **14 組核心內建 Scheme**（由 `build_standard_mount_rules` 建構並結合 `VfsCapabilities` 能力遮罩）：
  - 唯讀追蹤／非追蹤：`yscb://`、`yscb.host://`、`module://`、`module.mirror://`、`snapshot://`、`yscb.venv://`
  - 可讀寫追蹤：`project://`、`module.source://`、`config://`、`storage://`
  - 本機持久化可讀寫：`config.local://`、`storage.local://`
  - 暫存可重建可讀寫：`module.build://`、`cache://`
- **模組貢獻 Scheme**（透過 `core` 擴充點 `uri_schemes` 動態註冊）：如 `dev` 貢獻 `module.release://`；`knowledge-db` 貢獻 `kdb.docs://`；`agents-workflow` 貢獻 `aw.standard://`、`aw.template://`、`aw.plans://`、`aw.archived://`、`aw.roadmap://`。
- **隔離與唯讀保護不變量**：
  - `@/` 語法自動綁定呼叫者自身 `module_id`（如 `storage.local://@/index.db`）。
  - 核心獨占 Scheme（`yscb`、`yscb.host`、`module`、`module.mirror`、`snapshot`、`yscb.venv`）禁止下游寫入；模組隔離 Scheme（`config.local`、`cache`、`storage.local`）禁止跨模組寫入（其中 `config.local` 同時實施跨模組讀隔離）。
  - `AccessPolicy` 允許透過 `core` 組態 `vfs_access.extra_writable_schemes` 僅對 `module.source`、`module.build`、`config` 進行最小特權授權（如授權 `dev`），並透過 `ReadonlyPolicy`（聚合 `/readonly` 空間）與 `vfs_access.readonly_tunnel_modules` 控制唯讀保護與受控穿隧。

---

## 3. 2×2 組態矩陣與 `Contributes` 2.0

### 3.1 2×2 組態矩陣 (`ConfigStore`)

| 維度 | Git 追蹤（團隊共享） | 不入版控（本機覆寫與機密） |
| :--- | :--- | :--- |
| **宿主層 (Host)** | `yscb.config.json`（`yscb_root`、`default_provider`、`installed_modules`） | `yscb.config.local.json`（僅允許覆寫 `yscb_root` 與 `default_provider`） |
| **模組層 (Module)** | `config://<mod>/config.project.json`（團隊預設值與行為開關） | `config.local://<mod>/config.local.json`（個人覆寫與機密欄位，強制 POSIX `0o700`/`0o600`） |

- **Schema 驗證與自動補齊**：模組可選配 `config.schema.json` 與 `configurable/*.tmpl`，由 `infill_json_object` 補齊缺失鍵並經 `DataclassCodec` 強型別還原；所有公開檢查視圖（`config inspect`）對 `secret_field` 與敏感鍵自動脫敏為 `[REDACTED]`。
- **快照保護**：`SnapshotVault` 於部署異動前自動留存組態與安裝快照，並嚴格排除 `config.local/`、`storage.local/` 與 `.cache/`。

### 3.2 `Contributes` 2.0 宣告式擴充

模組可於 `contributes/<host>.json`、專案可於 `config://<host>/contribute.json` 進行免改源碼之 JSON 擴充。宿主模組以 Python `@dataclass` 定義 `ExtensionPointSpec` 作為唯一真理來源（如 `core` 內建 `uri_schemes`、`spaces`、`locales`、`gated_allow_rules`、`health_checks`），編譯階段自動產出 JSON Schema 並提供不可變強型別聚合結果與離帶來源追蹤（`ProvenanceGraph`）。

跨領域能力亦採同等宣告式組合：例如 `agents-workflow-coding` 透過 `contributes/knowledge-db.json` 向領域無關之 `knowledge-db` 註冊 7 類 `coding.*` 文檔分類與 `check_coding_docs` 檢核器，並透過 `contributes/agents-workflow.json` 向 `agents-workflow` 掛載軟體研發工作流與技能，無需在底層引擎寫入任何軟體領域耦合邏輯。

---

## 4. Warm Daemon 與 Cold CLI 派發模型

全系統命令入口（CLI、SDK、Daemon RPC、事件訂閱與定時排程）統一收斂至 `RuntimeDispatcher` 並回傳強型別 `TaskOutcome`（攜帶 `ok`、`value`、`error`、`executed_hot`、`rendered_text`、`exit_code` 與事件／收尾診斷）：

| 派發模式 (`DispatchMode`) | 執行路徑與行為 | 典型任務 |
| :--- | :--- | :--- |
| **`HYBRID`（預設）** | 優先走每工作區常駐 `WorkspaceDaemon`（透過 `execution.rpc` 長度前綴全雙工 socket 訊框與熱 Tier 1 Worker 池毫秒級回應）；Daemon 未啟動時由 `SingleFlightDaemonSpawner` 自動背景拉起；附帶 `--cold` 旗標時強制走本機單次冷啟動 | 查詢、索引、`ast` / `kdb` / `aw` 常規指令 |
| **`COLD_ONLY`** | 強制繞過常駐 Daemon 於獨立隔離冷進程執行；維護與清庫類操作避免持有常駐檔案句柄 | `ast clean`、`kdb clean`、套件安裝／移除／回滾 |
| **`DAEMON_ONLY`** | 僅於常駐 Daemon 內執行或直接控制 Daemon 生命週期 | `daemon` 管理與背景常駐協調任務 |

- **零匯入快速 CLI 路由**：`core.surface.cli` 透過預編譯快取 `tasks.index.json` 完成命令解析與 `-h`/`--help` 渲染，無需在命令解析階段匯入任何下游業務源碼。
- **生命週期與靜止屏障**：`WorkspaceDaemon` 搭配 `IdleTtlMonitor`（預設 `idle_timeout_sec: 600.0`）與三路檔案監視；升級、重載或移除模組時，經由 `LifecycleReloadGate` 執行全域 `QUIESCE` 排空屏障後再安全切換或回收。

---

## 5. 四級權限安全模型與 `gated_allow_rules`

CLI 入口於派發前先以 5 層防降級偵測分類 `CallerMode`（`HUMAN_TTY`、`NON_TTY`、`AGENT`、`CI_PIPELINE`），再透過 `evaluate_security_gate` 依 `SecurityTier` 執行 4×3 安全守門：

| 安全等級 (`SecurityTier`) | `HUMAN_TTY` | `NON_TTY` / `AGENT` | `CI_PIPELINE` |
| :--- | :--- | :--- | :--- |
| **`SAFE`** | 直接執行 | 直接執行 | 直接執行 |
| **`CONDITIONAL`** | 直接執行（須滿足前置條件） | 直接執行（須滿足前置條件） | 直接執行（須滿足前置條件） |
| **`GATED`** | 互動提示 `[y/N]` 確認 | 預設拒絕並簽發 300 秒單次 `--approve=<token>`（綁定 `task_id` 與參數 SHA-256，存於 `ApprovalTokenStore`，焚毀即失效；若 `security.allow_noninteractive_approve=false` 則全面封鎖） | 預設拒絕；僅於顯式設定 `YSCB_CI_APPROVE_GATED=1` 或 `security.ci_approve_gated=true` 時放行 |
| **`CRITICAL`** | 互動要求輸入確認詞組（如目標模組名或 `CONFIRM`）；**嚴禁 `--approve`** | **硬性阻斷**（禁止 `--approve=<token>`） | **硬性阻斷**（禁止 `--approve=<token>`） |

### `gated_allow_rules` 與 `security.gated_allow_patterns` 受控降級白名單

對於 `GATED` 任務中無破壞性或受控本地熱部署之特定子模式，系統支援以正規化指令字串（`canonical_command`）進行全字串正則比對（`re.fullmatch`），命中即自動降級為 `CONDITIONAL` 直通（免簽發 `--approve` 權杖）：

1. **模組貢獻來源**：`core` 內建擴充點 `gated_allow_rules`（策略 `UNIQUE`），包含 `core` 內建之 `core.restore_default`（放行常規 `restore` / `restore --offline`）以及 `dev` 模組貢獻之 `dev.install_local_build`（放行本地 `@build` 熱部署）與 `dev.bump_dry_run`（放行零異動預檢）。
2. **專案組態來源**：`core` 組態鍵 `security.gated_allow_patterns`（正則字串清單）。
3. **Fail-Closed 保護**：組態層或擴充規則損毀時自動以 Fail-Closed 略過白名單並維持嚴格 `GATED` 守門；此白名單**絕不影響 `CRITICAL` 等級任務**。

---

## 6. `Honest-but-Buggy` 威脅模型基準

YS-Codebase 2.0 定位為**本機開發者工具與受信任模組生態系**，安全工程深度嚴格收斂於 **「防善意但有 Bug 之模組與 AI 誤操作（Honest-but-Buggy Baseline）」**：

- **明確防禦範圍（必守底線）**：
  - 入口邊界一次性強型別與 Schema 校驗（`DataclassCodec`、純型別斷言）。
  - 基本路徑防穿越（拒絕 `..`、Zip Slip、基本 `is_symlink()`／Reparse Point 攔截）。
  - 原子寫入（`.tmp` 暫存檔搭配 `os.replace`）與跨進程 `FileLock` 協調。
  - 工作區邊界、`config.local://`（`0o700`/`0o600` + 自動脫敏）、`storage.local://` 與 `/readonly` 基本隔離。
  - 套件 SHA-256 校驗、單次 `--approve=<token>` 守門與 `CRITICAL` 人類終端硬阻斷。
- **明確非防禦範圍（過度防禦紅線）**：
  - 不假設多租戶敵對沙盒環境。
  - 嚴禁引入不可維護的底層黑魔法（如覆寫全域直譯器／執行緒鉤子、執行期堆疊幀呼叫者攔截、對抗級微觀檔案系統競態防護或系統底層權限黑盒操作）。
  - 內部受信任路徑避免重複型別樣板與過度複雜狀態機，以精簡可讀骨架為優先。
