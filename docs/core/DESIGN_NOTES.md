---
doc_type: "coding.adr"
status: "active"
source_paths:
  - "yscb.py"
  - "yscb/source/core/core/filesystem/storage/database.py"
  - "yscb/source/core/core/packaging/env/pool.py"
  - "yscb/source/core/core/packaging/installer/deployer.py"
  - "yscb/source/core/core/execution/rpc/channel.py"
  - "yscb/source/core/core/execution/daemon/service.py"
  - "yscb/source/core/core/execution/runtime/module_slot.py"
  - "yscb/source/core/core/surface/cli/approval.py"
  - "yscb/source/core/core/surface/cli/entrypoint.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./reference.md"
  - "./guide.md"
  - "./execution.md"
  - "./packaging.md"
  - "./surface.md"
  - "../_project/OVERVIEW.md"
last_updated: "2026-12-26"
---

# `core` 與 `yscb.py` 設計備忘與防坑邊界 (`DESIGN_NOTES`)

本文件集中收錄 `core` 微內核與純標準庫啟動器 `yscb.py` 中不可打破之跨平台妥協、競態護欄、安全邊界與不變量。修改核心實作前請先檢視對應條目。

---

## `DN-01`：`Honest-but-Buggy` 威脅基準與禁止直譯器黑魔法

> [!CAUTION]
> **嚴禁在 `core` 內引入覆寫全域 `builtins` / `importlib` / `threading` 鉤子或 `sys._getframe` 堆疊攔截之「對抗式多租戶沙盒」機制。**

- **設計動機**：YS-Codebase 2.0 定位為本機開發者工具與受信任模組生態，預設防禦「善意但有 Bug 之模組與 AI 誤操作」，而非敵對任意程式碼沙盒。
- **落地邊界**：
  - 入口邊界保留一次性型別／Schema 校驗、路徑防穿越（`..` / Zip Slip / `is_symlink_or_reparse`）、原子寫入（`.tmp -> os.replace`）、套件 SHA-256 與 `--approve=<token>` / `--allow-bootstrap-mutation` 防誤觸守門。
  - Tier 0 隔離採標準 `sys.meta_path`（`_ScopedModuleFinder`）與模組局部 `__builtins__["__import__"]` 轉發（見 `core/execution/runtime/module_slot.py`），跨模組匯入紀律交由靜態 AST 檢核（`dev check`）把關；需硬性隔離之模組一律配置 `venv_group` 進入 Tier 1 子進程。

---

## `DN-02`：純標準庫啟動器（`yscb.py`）與零盲猜自舉邊界

> [!CAUTION]
> **`yscb.py` 必須維持 100% Python 3.11+ 純標準庫自包含，且 `.modules/core` 缺失還原嚴禁硬編碼預設版本號或私自回退官方遠端 URL。**

- **設計動機**：啟動器在 `.modules/core` 尚未物化或損毀時仍須可獨立執行 `init`、`self-update` 與確定性還原，若引入第三方或 `core` 頂層匯入將導致雞生蛋死鎖。
- **關鍵不變量**：
  - `DEFAULT_SELF_UPDATE_URL` 與 `DEFAULT_PROVIDER_URL` 物理獨立，避免開發者切換自訂套件 Provider 時意外劫持啟動器自更新來源。
  - 非人類互動環境（`AGENT` / `CI` / `NON_TTY`）執行 `init --fix` 或 `self-update` 強制要求 `--allow-bootstrap-mutation`，否則回傳 `security_gated`（退出碼 `4`）。
  - Windows 重解析點檢查僅攔截 `IO_REPARSE_TAG_SYMLINK`（`0xA000000C`）與 `IO_REPARSE_TAG_MOUNT_POINT`（`0xA0000003`），刻意放行 OneDrive／WOF 雲端佔位重解析點，避免雲端同步工作區誤報拒絕存取。

---

## `DN-03`：`virtiofs` / FUSE 下 SQLite WAL 唯讀 `?mode=rw` + `PRAGMA query_only = ON` 防 SIGBUS

> [!CAUTION]
> **切勿將 `ModuleDatabase` 唯讀連線改回預設直接以 `?mode=ro` 開啟，亦切勿移除 POSIX 殘留 `-shm` 清理與遷移後重開寫連線邏輯！**

- **工程根因**：在 Docker Desktop / Dev Container 常見之 `virtiofs` 或 FUSE 掛載上，SQLite WAL 資料庫若以 `?mode=ro` 映射 `-shm`（WAL-index），或於新建遷移／崩潰殘留 `-wal` 後立即掛載唯讀連線池，會因 `ftruncate` + `mmap` 頁快取不同步直接觸發底層 **`SIGBUS` 秒殺進程**（Python 層無法捕獲）。
- **實作對策（`core/filesystem/storage/database.py`）**：
  1. 唯讀連線優先使用 `?mode=rw` 開啟並立即執行 `PRAGMA query_only = ON` 鎖死唯讀語意，僅當作業系統層級拒絕寫入（`sqlite3.OperationalError`）時才回退 `?mode=ro`。
  2. 開庫前若 POSIX 上無其他進程持有 WAL-index 鎖（非阻塞 `fcntl.lockf`），先安全移除殘留 `-shm`；若偵測到非空殘留 `-wal` 則以寫連線執行 `PRAGMA wal_checkpoint(TRUNCATE)`。
  3. POSIX 執行完遷移或殘留 WAL 截斷後，立即關閉寫連線、清除無主 `-shm` 並重新開啟寫連線，徹底消除首次唯讀池映射之 `SIGBUS`。
  4. Windows UNC 路徑經 `PureWindowsPath.as_uri()` 產出 `file://server/share/...` 時，須先正規化為 SQLite 要求之四斜線 `file:////server/share/...`。

---

## `DN-04`：`virtiofs` / 9p 禁止符號連結環境下之 `venv` `lib64` 預建妥協

> [!CAUTION]
> **切勿移除 `ImmutableVenvPool` 建置前在 Linux 預建 `lib64` 目錄之步驟；否則於 `virtiofs` / 9p 掛載磁碟建立 Tier 1 虛擬環境將直接失敗。**

- **工程根因**：Linux 64 位元 Python 標準庫 `venv` 建立環境時會無條件嘗試建立 `lib64 -> lib` 符號連結，在關閉符號連結支援的 Windows 宿主掛載（`virtiofs` / 9p）上將拋出 `OSError` 中斷建置。
- **實作對策（`core/packaging/env/pool.py`）**：建置前偵測到目標掛載不支援符號連結時預先建立實體 `lib64` 目錄，使 `stdlib venv` 跳過建立符號連結並正常完成純 wheel（`--only-binary :all:`）安裝。

---

## `DN-05`：CLI 安全策略 Fail-Closed、`CRITICAL` 硬阻斷與 Agent PTY 防誤判

> [!CAUTION]
> **安全組態層任何損毀均須 Fail-Closed 收緊至最嚴格狀態；`SecurityTier.CRITICAL` 嚴禁支援 `--approve` 或正則白名單，且 `CallerMode` 必先辨識 Agent 再檢查 `isatty()`。**

- **關鍵不變量（`core/surface/cli/{caller_mode,approval,entrypoint}.py`）**：
  1. **防 PTY 誤判**：AI Agent 執行於虛擬終端（PTY）時 `stdin.isatty() and stdout.isatty()` 為 `True`，故 `CallerMode` 強制先比對精準 Agent Session 環境鍵與 `security.agent_env_prefixes`，並封鎖 Agent 透過 `YSCB_CALLER_MODE=human|ci` 降級。
  2. **損毀即收緊**：`yscb.config*.json`、`config/core/config.project.json`、`config.local/core/config.local.json` 若任一層 JSON 損毀、非合法型別、正則無效或為符號連結，立即關閉非互動審批、CI 自動審批與所有 `gated_allow_patterns`／`gated_allow_rules`，且將 `HUMAN_TTY` 強制降級為 `NON_TTY`。
  3. **`CRITICAL` 雙重硬牆**：`evaluate_security_gate` 遇 `SecurityTier.CRITICAL` 時若收到 `--approve` 仍會焚毀權杖並明確拒收；非 `HUMAN_TTY` 一律硬阻斷；`HUMAN_TTY` 提示前先清空終端輸入緩衝（POSIX `tcflush` / Windows `FlushConsoleInputBuffer`）防預先輸入緩衝誤確認。

---

## `DN-06`：RPC 先確認收單再產生副作用，與客戶端唯讀 `daemon.json` 鐵律

> [!CAUTION]
> **所有 `InboundCallHandler.on_call` 實作必須先送出並確認 `CALL_ACCEPTED` 再執行任何副作用；外部客戶端嚴禁修改或刪除 `.cache/daemon/daemon.json`！**

- **工程根因**：
  1. 若業務副作用早於 `CALL_ACCEPTED` 執行，客戶端在網路瞬間中斷時會收到 `RemoteCallOutcome.was_accepted == False` 並自動重連／冷重跑，造成非冪等任務重複執行。
  2. 若慢半拍的外部客戶端連線舊埠失敗就自行刪除 `daemon.json`，高並發下會誤刪剛剛啟動完成之新 Daemon 所寫入的端點檔，導致所有後續請求失去熱派發目標。
- **實作對策（`core/execution/rpc/channel.py`）**：收單閘門先送出 `CALL_ACCEPTED`，確認回傳 `True` 才推進派發，收單後斷線一律 Fail-Closed 回報 `ErrorCode.TRANSPORT_LOST`；`probe_daemon_endpoint` 100% 唯讀，僅持有獨佔 `daemon.lock` 之 Daemon 自身有權寫入與刪除 `daemon.json`。

---

## `DN-07`：Daemon 雙鎖分離、`spawn_probe.json` 沙盒回收熔斷與嚴格鎖序

> [!CAUTION]
> **外部客戶端嚴禁以獨佔模式探測 `daemon.lock`；所有檔案鎖與記憶體鎖必須嚴守單向無環鎖序，且絕不可在持有 `_cond` 時執行阻塞檔案鎖或執行緒 `join()`。**

- **工程根因**：多進程同時觸發 `auto_spawn` 若直接競爭 `daemon.lock` 會與真正 Daemon 進程互相搶鎖早退；此外部分容器／Agent 沙盒會於命令結束後靜默回收背景子進程，若不熔斷將造成每次 CLI 呼叫都白白拉起隨即被殺的 Daemon。
- **實作對策（`core/execution/daemon/{service,spawn_probe}.py`、`core/execution/runtime/gates.py`）**：
  1. 客戶端僅競爭 `.cache/daemon/spawn.lock` + `spawn_lease.json`（`SingleFlightDaemonSpawner`）；`spawn_probe.json` 以 `hostname|platform` 分鍵累計異常消失次數，達 `REAP_THRESHOLD = 2` 即暫停自動拉起（`YSCB_FORCE_DAEMON=1` 可覆寫；任一次乾淨退出歸零）。
  2. 套件交易嚴守跨進程鎖序 `installer.lock -> tx_orchestrator.lock -> package_engine.lock`；執行期閘門嚴守 `_op_lock -> _cond` 並將 `stop_accepting()`、`installer.lock` 探測與監視器 `join()` 全數移出 `_cond` 外。

---

## `DN-08`：同單步事件基準鏈平行分支，與禁止全域 `flush_events()`

> [!CAUTION]
> **嚴禁將 `TaskLocalOutbox.stage` 改為在單步內原地遞增覆寫 `base_lineage`，亦嚴禁新增強制提前排空他人待處理事件之全域 `flush` API。**

- **工程根因**：單一任務在一次執行中連續發射多顆同型 `EventId` 屬合法平行兄弟事件；若在單步內原地覆寫 `base_lineage`，第二顆事件立即觸發假自環 `EventCycleError`。反之若開放全域 `flush`，巢狀任務將破壞雙緩衝 Turn 的批次折疊與因果可預測性。
- **實作對策（`core/execution/event/engine.py`）**：所有單步內 `emit` / `emit_imm` 皆自入站不可變 `base_lineage` 平行呼叫 `advance()`；主控端在請求資源鎖前先行執行 `EventBatchEnvelope.filter_for_subscription`，杜絕未命中過濾條件之無關事件誤觸發 `PREEMPT` 或污染下游因果鏈。

---

## `DN-09`：Tier 1 Worker 密鑰啟動檔即刪與共置毒丸模組隔離

> [!CAUTION]
> **切勿將 `_YSCB_WORKER_AUTH_TOKEN` 寫入命令列參數或磁碟啟動檔，亦切勿在預熱失敗時將同 `venv_group` 健康兄弟模組一併標記永久失效。**

- **實作對策（`core/execution/runtime/{worker_pool,worker_entry}.py`）**：
  1. `WorkerBootstrapConfig` 以 `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW`（`0o600`）獨佔寫入 `.wboot_<boot_id>.json` 並以 `--boot-file` 傳遞，子進程與主控端均於 `finally:` 立即刪除；認證權杖僅透過 `_YSCB_WORKER_AUTH_TOKEN` 環境變數注入並於子進程首步彈出移除，避免從 `ps` / `/proc` 外洩。
  2. 共置 `venv_group` 子進程於預熱期因單一模組崩潰（`SIGBUS` / `SIGSEGV` / 匯入例外）退出時，主控端逐一探測並僅將毒丸模組隔離為 `ErrorCode.WORKER_CRASHED`，重啟子進程恢復其餘健康同儕服務。

---

## `DN-10`：純記憶體 `.modules/core` 基線快照與核心異動安全排空退出

> [!CAUTION]
> **切勿嘗試在執行中的常駐 Daemon 直譯器內原地熱重載 `core` 自身模組！**

- **工程根因**：`core` 承載執行中的 `RuntimeDispatcher`、鎖物件、類別指標與執行緒迴圈，原地 `importlib.reload` 會導致新舊類別 `isinstance` 失效、殘留執行緒與不可預期狀態撕裂。
- **實作對策（`core/execution/daemon/service.py`）**：`WorkspaceDaemon` 於 `__init__` 擷取記憶體載入當下 `.modules/core` 之純記憶體內容 SHA-256 基線（正規化 `manifest.json` 預設欄位防回滾誤報）；一旦重載或靜默恢復偵測 `core` 實質變動，嚴格執行 `DRAINING` 排空在途請求 -> 關閉監聽、刪除自身 `daemon.json` -> 釋放 `daemon.lock` 後乾淨退出，由後續呼叫自動經 `auto_spawn` 拉起新版進程。

---

## `DN-11`：`AtomicPackageDeployer` 目錄替換鎖重試與就地原子同步降級

> [!CAUTION]
> **切勿將 `.modules/<mod>` 換版簡化為單次裸 `os.replace(staging, target)`！在 Windows NTFS 與 Linux `virtiofs` 上，已載入模組之短暫目錄句柄鎖會直接觸發 `PermissionError` / `EBUSY` 導致安裝失敗或半殘目錄。**

- **工程根因**：即使已先對線上 Daemon 送出 `QUIESCE`，Windows 索引器、防毒掃描或容器 `virtiofs` 宿主管線仍可能在短暫時間窗內持有 `.modules/<mod>` 目錄句柄，使原子目錄更名失敗。
- **實作對策（`core/packaging/installer/deployer.py`）**：
  1. 雙向目錄更名均透過 `_replace_dir_with_lock_retry` 對 `PermissionError` / `EACCES` / `EBUSY` / `EPERM` 執行有界退避重試。
  2. 若重試仍受鎖阻擋，無論於 `target -> old` 或 `staging -> target` 階段，皆先以 `.yscb_probe` 確認目標目錄可寫後降級至逐檔備份原子同步（`_inplace_atomic_sync_directory` + `_precompile_staged_bytecode`），任一檔失敗即全量還原原檔案，換版完成後清理死行程 `.old_*` / `.staging_*` 殘留。
