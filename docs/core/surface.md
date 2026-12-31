---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/core/core/surface/sdk"
  - "yscb/source/core/core/surface/cli"
  - "yscb/source/core/core/surface/bootstrap"
  - "yscb.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./reference.md"
  - "./guide.md"
  - "./execution.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-31"
---

# Domain 6：對外門面、組裝根與純標準庫啟動器（`core.surface` & `yscb.py`）

`core.surface` 承載所有面向模組開發者、外部宿主程式與終端機（人類／AI Agent／CI）的入口契約，並透過唯一組裝根 `core.surface.bootstrap` 串接底層五大領域；根目錄 `yscb.py` 則提供零外部依賴之自舉與微內核委派。

---

## 1. 兩層零反射 SDK 編譯架構（`core.surface.sdk` & `sdk.advanced`）

SDK 公開門面分為完全互斥之兩層（`core.surface.sdk` 63 符號與 `core.surface.sdk.advanced` 45 符號，完整匯出查表見 [reference.md](./reference.md)），前者經 PEP 562 `__getattr__` 按需延遲載入以維持零執行期 I/O。

### 宣告式 DSL 編譯與生命週期規則
- **類別定義期零反射編譯**：`Module` 與協變泛型 `TaskGroup` 透過內部 Metaclass 於定義期收集裝飾器並編譯為強型別 `TaskMetadata` 與 `YscbModule`；模組入口若未定義 `create_module()`，載入器自動偵測唯一具象 `Module` 子類。
- **定義期靜態約束**：具象 `Module` 必須宣告合法 `ModuleId`；`config_type` 必須為無 `Any` 之 `@dataclass(frozen=True, slots=True)`；每模組至多 1 個 `@on_migrate` 方法（簽名 `(self, req: MigrationRequest, ctx: TaskContext) -> None`，編譯為 `TaskId(f"{id}.yscb_on_migrate")` 且禁止疊加其他裝飾器，因升級遷移於 `skip_module_init=True` 下執行，需以 `with ModuleEnv(ctx.workspace_root) as env:` 局部開關資源）。
- **LIFO 資源自動釋放**：`ModuleEnv.open_database` 強制落點 `storage.local://@/<name>.db` 並自動呼叫 `ModuleEnv.register_closer`；卸載時依逆序關閉所有已註冊 closer、`group.on_close()` 與 `module.on_close()`。

---

## 2. 零匯入靜態 CLI 與幫助引擎（`core.surface.cli`）

`core.surface.cli` 直讀隨包 `.modules/<mod>/tasks.index.json`（並依各模組索引檔、`manifest.json` 與宿主組態之 `(mtime_ns, size)` 指紋按需重建 `.cache/tasks.index.json`），於零載入任何業務模組源碼下完成路由、參數預檢、`--help` 渲染與 `Did you mean` 建議。

### 2.1 語境感知全域旗標萃取與共享別名樹

全域旗標與退出碼查表見 [reference.md](./reference.md)；內部解析引擎包含三項關鍵設計：

- **語境感知雙階段萃取**：`extract_global_flags` 與 `extract_contextual_global_flags` 搭配靜態命令樹區分中間位置選項值（如 `--pattern --json`）與尾端純全域保留旗標，避免誤攔截子命令參數或在漏填選項值時失去 `--json` 錯誤封套。
- **命令樹、互斥群組與共用模組別名**：
  - 同一 `Option.group` 下傳入 2 個以上選項於解析期直接拒絕；群組具預設任務時無參數執行預設動作，若遇未知子命令且預設任務不收位置參數則回報拼寫建議。
  - 2 個以上外掛模組宣告相同頂層 `module_aliases`（非 `core` 或正式 `ModuleId`）時自動合成 Prefix-Trie 虛擬聚合節點；無衝突子命令直通目標模組，命中跨模組碰撞時惰性拋出 `ErrorCode.CODEC_VALIDATION_FAILED` 提示改用正式模組名。
- **非阻塞更新提示**：非 `--json`、非沙盒且未設 `YSCB_NO_UPDATE_CHECK` 時執行 12 小時節流更新檢查（僅寫入 `stderr`）。

---

## 3. 五層 `CallerMode`、正規命令白名單與 4×3 安全守門

### 3.1 `CallerMode` 5 層優先序（防降級設計）

| 優先序 | 判定條件 | 結果 (`CallerMode`) |
| :---: | :--- | :--- |
| **1** | `YSCB_CALLER_MODE`（`agent` / `ci` / `non_tty` / `human`）：僅允許收緊限制；活躍 Agent 嚴禁覆寫為 `ci` 或 `human`，`human` 僅於真實雙向 TTY 且無 Agent/CI 標記時放行 | 顯式模式（受防降級守衛約束） |
| **2** | 精準 AI Agent 活躍 Session 鍵（`ANTIGRAVITY_*`、`AGY_*`、`CLAUDECODE`、`CLAUDE_CODE_SESSION_ID`、`CODEX_*`、`AIDER_SESSION`、`CURSOR_AGENT`、`WINDSURF_AGENT`、`GEMINI_CLI`、`OPENCODE` 及 `security.agent_env_prefixes`），**優先於 `CI` 與 `isatty()`**，並同步辨識宿主方言（`nouns-antigravity`、`nouns-claude`、`nouns-codex` 等） | `CallerMode.AGENT` |
| **3** | 標準 CI 變數（`CI`、`GITHUB_ACTIONS`、`GITLAB_CI`、`JENKINS_URL`、`TF_BUILD`、`BUILDKITE`、`CIRCLECI`、`TRAVIS`、`BITBUCKET_BUILD_NUMBER`） | `CallerMode.CI_PIPELINE` |
| **4** | `not stdin.isatty()` 或 `not stdout.isatty()` 或 `TERM == "dumb"` | `CallerMode.NON_TTY` |
| **5** | 其餘情況（真實雙向互動終端且無 Agent／CI 標記） | `CallerMode.HUMAN_TTY` |

### 3.2 正規 CLI 字串化（`format_canonical_cli_command`）與受控 `GATED` 白名單

為讓特定受控子模式（例如 `@build` 本地熱部署或 `dev bump --dry-run`）在不鬆動全域 `GATED` 紅線的前提下順暢運作，CLI 在進入 `evaluate_security_gate` 前先以確定性格式正規化本次命令：

1. **確定性正規化規則（`format_canonical_cli_command`）**：
   - 剝除所有全域旗標（`--json`、`--cold`、`--profile` 等），以正規 `canonical_path` 起頭。
   - 依 `IndexedTaskEntry.args` 宣告順序輸出位置參數（省略尾端連續為預設值之選填位置參數；含空白、特殊字元或以 `-` 開頭之位置參數以 JSON 雙引號轉義）。
   - 依 `Option.long_name` **字典序**輸出所有必填或非預設值之長選項：布林輸出 `--<flag>`／`--no-<flag>`，純量與多值選項輸出 `--<long_name>=<value>`。
2. **雙源正則白名單聚合與 Fail-Closed 收緊**：
   - **工作區組態層**：`security.gated_allow_patterns`（合併 `yscb.config.json`、`yscb.config.local.json`、`config/core/config.project.json`、`config.local/core/config.local.json` 之非空合法正則清單）。
   - **模組貢獻擴充點**：`gated_allow_rules`（`core` 內建 `ExtensionPointSpec`，每筆具 `pattern`、`description`、`enabled`；僅於 `security.allow_contributed_gated_rules` 為 `true`（預設 `true`）時，聚合 `yscb.config.json` 已安裝模組之已啟用規則）。
   - **比對與降級語意**：僅適用於 `SecurityTier.GATED`（**絕不作用於 `CRITICAL`**）；未攜帶 `--approve` 且 `re.fullmatch(pat, canonical_command)` 命中時，直接簽發 `approval_scope={task_id}` 放行（視同 `CONDITIONAL` 直通）。
   - **Fail-Closed 守門**：任一安全組態層 JSON 損毀、非合法型別、含無效正則或為符號連結時，立即清空所有白名單、關閉 `allow_noninteractive_approve`／`ci_approve_gated`／`allow_contributed_gated_rules`，並將 `HUMAN_TTY` 降級為 `NON_TTY`。

### 3.3 `ApprovalTokenStore` 即焚權杖與守門管線

4×3 權限行為矩陣見 [spec.md](./spec.md)；內部實作以 `evaluate_security_gate` 與 `ApprovalTokenStore` 保障單次即焚與 Fail-Closed：

- **`ApprovalTokenStore` 即焚契約**：權杖以 8 碼十六進位隨機字串寫入 `.cache/core/pending_approvals.json`（`0o600` + `FileLock`，有效 300 秒），透過 `compute_approval_args_hash` 綁定 `(task_id, normalized_input)` 之 SHA-256。`ApprovalTokenStore.consume_token` 使用常數時間 `hmac.compare_digest` 驗證；無論驗證成功或參數錯配均立即自磁碟焚毀，杜絕跨任務沿用或重放。
- **`CRITICAL` 雙重硬牆**：`evaluate_security_gate` 遇 `SecurityTier.CRITICAL` 時若收到 `--approve` 仍會焚毀權杖並明確拒收；`HUMAN_TTY` 確認前先清空終端輸入緩衝（POSIX `tcflush` / Windows `FlushConsoleInputBuffer`）防預輸入誤確認。

---

## 4. 頂層組裝根（`core.surface.bootstrap`）與內建 `CoreSystemModule`

`WorkspaceKernelFactory`（`core/surface/bootstrap/factory.py`）為全系統唯一跨六域組裝點，將底層實作轉接至 `execution.runtime` 所定義之四大消費端 Port：

```mermaid
flowchart TD
    F["WorkspaceKernelFactory.create / open_cli_session"] --> M["metadata: ConfigStore (ConfigViewPort)<br/>SnapshotVault / ContributesAggregator"]
    F --> V["filesystem: UriMountTable / ReadonlyPolicy<br/>VfsEchoGuard (VfsEchoGuardPort) / VfsHub"]
    F --> S["filesystem.space: SpaceRegistry / SpaceScanner<br/>GitignoreMaterializer (回綁 ReadonlyPolicy)"]
    F --> P["packaging: ImmutableVenvPool / OfflinePackageEngine"]
    M --> A["ModuleProviderAdapter (ModuleProviderPort)"]
    P --> A
    F --> D["RuntimeDispatcher<br/>(CoreSystemModule + 已安裝模組)"]
    A --> D
    V --> D
    S --> D
    D --> W["WorkspaceDaemon + SingleFlightDaemonSpawner (DaemonSpawner)"]
```

### 4.1 延遲建核與熱 RPC 快速路徑（`lazy_sessions.py`）
- `WorkspaceKernelFactory.open_cli_session` 回傳延遲會期 `LazyCliKernelSession`，在零匯入 `--help` 或直連線上 Daemon 時避免過早建立完整 `WorkspaceKernel`。
- `LazyCliKernelSession.try_fast_hot_invoke` 在滿足以下前置條件時，直接編碼 `DaemonRpcInvokeEnvelope` 經 `call_ephemeral_daemon_rpc` 送往線上 Daemon：未指定 `--cold`、尚未建核、同工作區頂層非事件鏈／非巢狀／非 `core.daemon.start`、`.cache/daemon/daemon.json` 存在、未啟用需客戶端自持之飛航日誌寫手，且靜態索引驗證目標任務非 `COLD_ONLY`、`SelfMutationScope.NONE` 且非 `interactive_tty`。若於 `CALL_ACCEPTED` 之後斷線，嚴格 Fail-Closed 回報 `ErrorCode.TRANSPORT_LOST` 絕不重跑；受理前失敗則無縫退回完整 `ensure_kernel()`。

### 4.2 `CoreSystemModule` 內部任務群組與 `SelfMutationScope` 標記

所有對外系統 CLI 指令清冊與旗標見 [reference.md](./reference.md)；在內部架構上，`CoreSystemModule` 以 6 組宣告式 `TaskGroup`（`DaemonTaskGroup`、`PackageTaskGroup`、`ConfigContributesTaskGroup`、`VfsReadonlyTaskGroup`、`SpaceGitignoreTaskGroup`、`EnvTaskGroup`）加上內建 SDK／Daemon 回呼任務構成，並透過 `MUTATION_SCOPE_BY_TASK` 標記突變邊界：

- **`SelfMutationScope.MUTATES_CORE`**：`install`、`update`、`rollback`（需防範線上 Daemon 原地重載，強制走 `COLD_ONLY` + `QUIESCE` 排空退出）。
- **`SelfMutationScope.MUTATES_MODULES`**：`reload`、`restore`、`remove`、`purge`、`env repair`、`env gc`（強制走 `COLD_ONLY` 並於受鎖交易中同步工作區中繼狀態）。
- **SDK 與內部排程回呼任務（`SelfMutationScope.NONE`）**：`core.compile_contracts`、`core.tasks.list`、`core.space.*`（含 `status_batch`、`files_batch`、`diff_batch`、`scan_batch`、`resolve_uris` 等 `SpaceClient` 後端）與 `core.watcher`、`core.config.on_changed`、`core.space.on_dynamic_mutated`（Daemon 監視與熱同步內部回呼）。
- **`PackageTaskGroup.doctor` Phase 2 受控並行排程**：`doctor` 驗證所有 `health_checks` 探針具 `SAFE`、`interactive_tty=False`、`SelfMutationScope.NONE` 且歸屬合法捐贈者後，透過 `run_parallel_with_inherited_tls` 將外部 Tier-1 子行程探針與單軌順序 Tier-0 探針批次並行重疊執行（避免多 Tier-0 同時載入造成 Python GIL 與 `importlib` 鎖爭用），並於主執行緒依 `(donor_id, check_key)` 確定性順序彙整輸出與修復建議。

### 4.3 套件交易防撕裂編排時序
1. **單向跨進程鎖序**：依序持有外層 `.cache/locks/installer.lock` -> 中層 `.cache/locks/tx_orchestrator.lock` -> 內層 `.cache/locks/package_engine.lock`。
2. **線上 Daemon 靜默**：發送 `CONTROL_QUIESCE(lease_sec=300.0)`（`finally` 保證 `CONTROL_RESUME`，若 `core` 異動則安全退出交由下次 `auto_spawn`）。
3. **卸載前置事件**：`remove`/`purge` 先發射有序 `MODULE_REMOVING_EVENT` 並清除目標模組動態空間。
4. **離線引擎部署與升級遷移**：執行 `SnapshotVault` 備份 -> 依賴求解 -> 校驗與 `.venv` 建置 -> 剝離 `*.tmpl` 原子替換 -> 派發升級模組 `@on_migrate`（任一失敗自動還原快照回滾）。
5. **全域收尾同步**：重建 `.cache/tasks.index.json`、同步 `ContributesAggregator` / `SpaceRegistry` / `.gitignore` / `/readonly`、執行環境 GC 並發射 `MODULE_INSTALLED_EVENT` / `WORKSPACE_RELOADED_EVENT`。

---

## 5. 純標準庫啟動器（`yscb.py`）

根目錄 `yscb.py`（`BOOTSTRAP_PROTOCOL_VERSION = 2`）為 100% Python 3.11+ 純標準庫單檔宿主，嚴禁匯入任何第三方套件或業務模組：

- **唯二無依賴冷自舉原語**：
  1. `yscb init [--provider=<url_or_path>] [--yscb-root=<rel>] [--offline] [--fix] [--ignore-sha256] [--allow-bootstrap-mutation]`：建立或修復 `yscb.config.json`（預設 `DEFAULT_PROVIDER_URL = "https://dl.ysnaive.com/yscb"`）並下載驗證（SHA-256 + CRC + Zip Slip）原子物化 `.modules/core`。空工作區首次 `init` 免額外旗標；非人類互動環境（`AGENT`/`CI`/`NON_TTY`）執行 `--fix` 須帶 `--allow-bootstrap-mutation`（否則退出碼 `4`）。
  2. `yscb self-update [--url=<url_or_path>] [--sha256=<hex>] [--offline] [--ignore-sha256] [--allow-bootstrap-mutation]`：使用與 `DEFAULT_PROVIDER_URL` 物理獨立之 `DEFAULT_SELF_UPDATE_URL = "https://dl.ysnaive.com/yscb/yscb.py"`，驗證 `.sha256` 與 Python AST 結構後原子替換 `yscb.py`；非人類互動環境強制要求 `--allow-bootstrap-mutation`。
- **確定性自舉還原（零盲猜）**：若 `yscb.config.json` 存在但 `.modules/core` 缺失或版本不健康，僅依組態既有 `provider` 與 `installed_modules["core"]["version"]`（支援 `pruned` 同三元組最高 `active` 補位）確定性還原，絕不回退硬編碼版本或預設遠端 URL。
- **純粹微內核委派**：其餘所有指令（含 `--help`、`daemon`、`install` 與全部業務模組指令）僅將 `{yscb_root}/.modules/core` 插入 `sys.path[0]`，傳入顯式 `(argv, host_dir, yscb_root)` 呼叫 `core.surface.cli.main` 並原樣透傳退出碼。
