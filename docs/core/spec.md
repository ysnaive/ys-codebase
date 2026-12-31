---
doc_type: "coding.spec"
status: "active"
source_paths:
  - "yscb.py"
  - "yscb/source/core/core/surface/cli/entrypoint.py"
  - "yscb/source/core/core/surface/cli/security_policy.py"
  - "yscb/source/core/core/surface/cli/render.py"
  - "yscb/source/core/core/surface/cli/notices.py"
  - "yscb/source/core/core/surface/cli/approval.py"
  - "yscb/source/core/core/surface/cli/caller_mode.py"
  - "yscb/source/core/core/surface/sdk/__init__.py"
  - "yscb/source/core/core/surface/sdk/advanced/__init__.py"
  - "yscb/source/core/core/filesystem/vfs/scoped.py"
  - "yscb/source/core/core/packaging/installer/engine.py"
  - "yscb/source/core/core/execution/daemon/service.py"
  - "yscb/source/core/core/execution/daemon/contracts.py"
  - "yscb/source/core/core/execution/daemon/scheduler.py"
related_docs:
  - "./README.md"
  - "./reference.md"
  - "./guide.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-30"
---

# `core` 下游使用端規格書 (`spec`)

本文件為 `core` 微內核與啟動器 `yscb.py` 的**外部可觀測行為唯一真理（SSOT）**，面向下游 CLI 使用者、AI Agent／CI 自動化與生態系模組開發者，明確界定預期外部行為與軟體缺陷（Bug）之判定準則。精確旗標、錯誤碼與組態查表見 [reference.md](./reference.md)；操作與排錯見 [guide.md](./guide.md)。

---

## 1. 啟動器與 CLI 外部行為契約

1. **零依賴啟動與確定性自舉**：
   - `yscb.py` 僅依賴 Python 3.11+ 標準庫；空目錄首次執行 `yscb init` 免額外授權旗標即可初始化 `yscb.config.json` 並物化 `.modules/core`。
   - 非人類互動環境（`AGENT` / `CI_PIPELINE` / `NON_TTY`）執行 `yscb init --fix` 或 `yscb self-update` 時，**必須**明確附帶 `--allow-bootstrap-mutation`，否則回傳 `security_gated`（退出碼 `4`）。
   - 當 `yscb.config.json` 已存在但 `.modules/core` 缺失或損毀時，啟動器僅依設定檔既定 `provider` 與已安裝 `core` 版本（支援 `pruned` 同三元組最高 `active` 補位）確定性還原，**絕不**靜默回退至硬編碼版本號或官方預設 URL。
   - 常規業務指令進入微內核前，啟動器以本地印記檔（`.cache/core/env_verify_stamp.json`）執行 3-stat 快路徑核驗；遇 `yscb.config.json`／`.modules/`／Python 版本異動即時觸發、或逾 `env_verify_interval_sec`（預設 `21600` 秒）執行週期純本地深度核驗，若偵測到缺失或版本／`.venv` 漂移且 `auto_restore_on_drift=true`（預設），則向 `stderr` 輸出進度並委派 `core restore` 自癒後接續執行原指令（豁免管理、說明與診斷指令，安全組態損毀時 Fail-Closed 退讓）。
2. **零匯入說明與參數解析**：
   - 任何 `-h` / `--help` 請求皆零載入業務模組源碼，以退出碼 `0` 輸出對應層級指令說明與 `Security` / `Dispatch` 等級。
   - 全域保留旗標（`--json`、`--cold`、`--approve=<token>`、`--host-dir=<path>`、`--profile`、`--profile-mem`）採語境感知萃取：出現於任務選項值位置（例如 `--pattern --json`）時視為任務值而非全域旗標；出現於參數尾端或命令前時正常生效。
   - 宣告互斥群組（`Option.group`）之選項若同次傳入 2 個以上，解析階段立即以 `CODEC_VALIDATION_FAILED`（退出碼 `2`）拒絕。
   - 若多支非 `core` 外掛模組共用相同頂層 `module_aliases`，無碰撞子命令自動路由至對應模組；發生子命令名稱碰撞時，惰性報錯並引導改用正式 `ModuleId`。
3. **輸出流紀律與退出碼**：
   - 啟用 `--json` 時，`stdout` **必須且僅能**輸出單一嚴格 JSON 物件（`TaskOutcome`），嚴禁混入人類排版、更新提示或剖析文字。
   - 更新漂移通知、人類模式下之 `event_diagnostics`／`teardown_diagnostics`、`--profile` / `--profile-mem` 瀑布樹與進度提示僅輸出至 `stderr`，絕不污染 `stdout`。
   - 未知指令統一回報 `TASK_NOT_FOUND`（退出碼 `3`）；若未知頂層指令對應 `yscb.config.json` 中尚未物化之模組，`remediation` 必明確指示執行 `python yscb.py restore`。
   - 錯誤退出碼固定映射：`0` 成功、`1` 一般／業務錯誤、`2` 參數或編解碼驗證失敗、`3` 任務不存在、`4` 安全／權限／TTY 阻斷、`124` 逾時、`130` 取消。

---

## 2. 4×3 安全守門與 `CallerMode` 外部預期

1. **`CallerMode` 不可降級辨識**：
   - AI Agent 即使運行於虛擬終端（PTY，雙向 `isatty() == True`），仍必須優先識別為 `AGENT`（優先序高於 `CI_PIPELINE` 與 `HUMAN_TTY`），且 `YSCB_CALLER_MODE` 僅能收緊權限，不可將活躍 Agent 降級為 `human` 或 `ci`。
2. **四級權限可觀測行為**：
   - **`SAFE` / `CONDITIONAL`**：本倉前景可直接執行；跨工作區呼叫仍受隔離守門。
   - **`GATED`**：
     - `HUMAN_TTY` 顯示操作摘要並互動確認 `[y/N]`。
     - `AGENT` / `NON_TTY` 嚴禁 `-y` 自動確認，必須走兩段式單次 `--approve=<token>`（權杖綁定 `(task_id, normalized_input)`，有效 300 秒，首次消費或參數不符均立即焚毀）。
     - `CI_PIPELINE` 預設阻斷，僅在顯式設定 `security.ci_approve_gated=true`（優先於環境變數 `YSCB_CI_APPROVE_GATED=1`）或走 `--approve` 時放行。
     - 若命令經確定性正規化（`format_canonical_cli_command`）後完全匹配（`re.fullmatch`）`security.gated_allow_patterns` 或已啟用之 `gated_allow_rules`，則降級視同 `CONDITIONAL` 直接放行。
   - **`CRITICAL`**（如 `purge`、`rollback`）：
     - 僅允許 `HUMAN_TTY` 互動輸入明確確認詞；`AGENT` / `NON_TTY` / `CI_PIPELINE` 一律硬阻斷（退出碼 `4`）。
     - **永不**接受 `--approve=<token>`（傳入時仍焚毀權杖並拒收），亦**永不**受任何白名單正則放行。
3. **Fail-Closed 安全原則**：
   - 若 `yscb.config.json`、`yscb.config.local.json`、`config/core/config.project.json` 或 `config.local/core/config.local.json` 任一層發生 JSON 損毀、安全欄位型別錯誤、正則無效或為符號連結，系統必須立即清空所有白名單、關閉非互動／CI 審批，並將 `HUMAN_TTY` 降級為 `NON_TTY`。

---

## 3. VFS 隔離、2×2 組態、邏輯空間與儲存契約

1. **顯式 `project_root` 與 Scheme B 隔離**：
   - 未設定 `project_root` 時，存取 `project://` 確定性回傳 `URI_UNDEFINED` 並附修復指引，絕不靜默回退至當前工作目錄（`cwd`）。
   - 業務模組透過 `ScopedVfs` 僅能向自身 `@/` 寫入 `config.local://`、`cache://` 與 `storage.local://`；非 `core` 永不可寫入 `config://core/` 與 `storage://core/`；`uri list` 對非 `core` 隱藏 `yscb://`、`config.local://`、`module.mirror://`、`snapshot://` 與 `yscb.venv://`，跨工作區額外隱藏 `storage.local://`、`cache://` 與實體路徑。
   - 路徑穿越（`..`）、符號連結與 Windows Junction／NTFS 資料流皆於邊界拒絕。
2. **2×2 組態與範本補齊**：
   - 有效組態嚴格按 `模組預設值 -> config.project.json -> config.local.json` 遞迴合併（物件合併、陣列與純量整筆覆蓋）。
   - `config set` 寫盤前依模組 Schema 驗證型別，非法即拒寫（`CONFIG_INVALID`）；機密欄位（`secret_field`）與內嵌憑證於檢視與日誌自動遮罩；`config inspect` 於本機頂層 CLI/RPC 或模組自查時額外回傳 `project_layer`、徹底剔除機密鍵之 `local_layer` 與排序之 `configured_local_secrets`，跨模組或跨工作區呼叫則嚴格不回傳上述分層明細。
   - 套件部署執行 `configurable/*.tmpl` 補齊時，僅補缺失鍵或建立尚不存在之設定檔，**絕不**覆蓋使用者既有設定；部署完成後 `.modules/<mod>/` 內不應殘留 `configurable/` 或 `.yscbignore`。
3. **儲存落點、`/readonly` 與 `.gitignore`**：
   - `ModuleDatabase` 與 `BlobVault` 僅允許建立於具備持久實體路徑且非版控的 `storage.local://@/`，禁止落盤於 `cache://`、`storage://`、`config://` 或 `project://`。
   - `/readonly` 合成空間同時於 VFS 層與 OS 檔案屬性層施加保護；受保護檔案（如 `dev` 託管之 `module.source://*/manifest.json`）未解鎖前禁止一般寫入（回報 `READONLY_VIOLATION`）。
   - `gitignore sync` 嚴守 Zero-Touch：當 `project://.gitignore` 受管區塊內容與現行位元組完全一致時，不執行寫盤亦不更動 `mtime`。

---

## 4. 套件交易、虛擬環境與常駐 Daemon 契約

1. **套件生命週期與回滾保證**：
   - `install` / `update` / `remove` / `restore` 執行前自動透過 `SnapshotVault` 建置可回滾快照（僅備份 `yscb.config.json`、`config/`、`storage/`，絕不備份 `config.local/` 與 `storage.local/`）。
   - `update` 預設鎖定同 Major 版本且優先處理 `core`；`install`/`update` 觸發之 `@on_migrate` 若失敗，須將工作區組態、`.mirror/`、`.modules/` 與該模組 `storage.local/` 全量原子回滾。
   - `remove`（別名 `rm`）保留 `config/` 與 `storage/`（加 `--clean` 額外清 `.cache/` 與 `storage.local/`），`core` 永不可移除；`purge` 永久清空目標模組五大空間；`restore` 遇遠端 `pruned` 版本時自動補位同 `(major, minor, patch)` 最高 `active` 版。
   - Tier 1 `.venv` 採內容定址不可變目錄並強制純 Wheel（`--only-binary=:all:`）；`env gc` 預設每群組保留最新 1 份未過期舊環境以支援離線 `rollback`。
2. **熱派發與 Daemon 行為保證**：
   - 預設優先經線上 `WorkspaceDaemon` 熱派發；`--cold` 或 `COLD_ONLY` 任務強制本地冷啟動隔離執行。
   - 請求在收單確認（`CALL_ACCEPTED`）前若連線失敗，客戶端可透明重連或降級冷跑；**一旦收單確認後連線中斷，必須 Fail-Closed 回報 `TRANSPORT_LOST`，絕不自動重跑非冪等任務**。
   - 查詢狀態（`daemon status` / `CONTROL_STATUS`）與心跳探測（`PING`）不續命 Idle TTL；若存在已啟用且週期大於 Idle TTL 之定時任務，Daemon 自動豁免逾時休眠。
   - 當 `.modules/core` 發生實質異動時，線上 Daemon 不執行原地熱重載，而是安全排空在途請求後乾淨退出，交由下次呼叫自動拉起新版。
   - Daemon 啟動就緒後比對 `.cache/daemon/offline_sync_fp.json`（涵蓋組態層與 `.modules/*/manifest.json` 雜湊）；僅於首次具實際組態檔開機或偵測到離線漂移時背景發射 `CONFIG_CHANGED_EVENT` 供訂閱模組補追，無離線異動則零事件。
   - `core` 內建 `gated_allow_rules` 條目 `core.restore_default`（`^restore(?: --offline)?$`），使對齊 `yscb.config.json` 之常規 `restore` / `restore --offline` 在健康工作區視同 `CONDITIONAL` 直通；`--ignore-sha256`、`--provider`、`--force` 與安全組態損毀仍維持 `GATED`。
   - `yscb doctor`（`SAFE` + `HYBRID`，預設純本地零網路，選配 `--remote` / `--strict`）採兩階段執行：Phase 1 零 Worker 靜態體檢，Phase 2 僅對健康且非降級模組依 `health_checks` 擴充點核驗同模組 `SAFE` + 非互動 + 無突變後並發聚合；退出碼預設僅含 `error` 回 `1`、`--strict` 含任一非 `ok` 回 `1`。

---

## 5. 下游模組 SDK 與 Contributes 2.0 契約

1. **兩層公開 SDK 邊界**：業務模組標準開發統一自 `core.surface.sdk` 匯入；宿主嵌入式呼叫（`YscbClient`）、記憶體測試（`InMemoryModule`）與進階診斷自 `core.surface.sdk.advanced` 匯入；兩層匯出集合完全互斥。
2. **宣告式 DSL 與執行隔離**：
   - `config_type` 必須為不含 `typing.Any` 之 `@dataclass(frozen=True, slots=True)`；每模組至多 1 個 `@on_migrate`；`GATED`/`CRITICAL` 與 `COLD_ONLY` 任務禁止掛載 `@on_event` 或 `@periodic`。
   - Tier 0 跨模組公開介面共享統一走 `yscb.<mod_pkg>.sdk` 並受 `manifest.dependencies` 直接依賴檢查約束；Tier 1 模組在獨立 `.venv` 子進程執行且具備對稱 `TaskContext` 服務注入。
3. **Contributes 2.0 雙模式行為**：
   - `contributes check` 採 `Strict Egress`（未知欄位、型別錯、`UNIQUE` 跨模組撞鍵或非法正則一律報 Error）；執行期聚合採 `Tolerant Ingress`（隔離壞欄位並記 Warning，不拖垮其他合法模組）。
   - `config/<target>/contribute.json` 與模組 `contributes/<target>.json` 同構；禁止 `contribute.local.json`（偵測時忽略並發出警告）。

---

## 6. 預期行為 vs. 軟體缺陷（Bug）快速判定表

| 觀測現象 | 判定 | 規範依據 |
| :--- | :---: | :--- |
| Agent 在 PTY 終端執行 `GATED` 指令仍被要求 `--approve=<token>`，即使 `isatty()` 為真 | **預期行為** | §2.1 Agent 優先於 `isatty()`，防 PTY 誤判 |
| `CRITICAL` 指令附帶 `--approve=<token>` 或設定白名單仍被拒收（退出碼 `4`） | **預期行為** | §2.2 `CRITICAL` 禁止非互動審批與白名單 |
| 未設定 `project_root` 時讀取 `project://` 報 `URI_UNDEFINED` 而未改讀 `cwd` | **預期行為** | §3.1 禁止隱式回退 `os.getcwd()` |
| `daemon status` 持續輪詢後 Daemon 仍於 Idle TTL 到期自動休眠 | **預期行為** | §4.2 `CONTROL_STATUS` 不續命 TTL |
| `core` 更新後線上 Daemon 退出而非原地重載 | **預期行為** | §4.2 核心異動安全排空退出由下次重拉 |
| `--json` 模式下 `stdout` 夾雜更新提示、`--profile` 樹或非 JSON 文字 | **軟體缺陷 (Bug)** | §1.3 `--json` 須保證 `stdout` 為單一嚴格 JSON |
| 請求收單（`CALL_ACCEPTED`）後連線中斷，系統自動重跑造成重複寫入副作用 | **軟體缺陷 (Bug)** | §4.2 收單後斷線必須 Fail-Closed 回 `TRANSPORT_LOST` |
| 安全組態檔 JSON 損毀或正則無效時，仍放行白名單或維持 `HUMAN_TTY` | **軟體缺陷 (Bug)** | §2.3 違反 Fail-Closed 安全收緊契約 |
| 套件升級後覆蓋使用者已修改之 `config/<mod>/config.project.json` 既有值 | **軟體缺陷 (Bug)** | §3.2 `infill_json_object` 僅補缺失鍵不覆蓋既有值 |
| 模組於 `cache://` 或 `storage://` 成功開啟 `ModuleDatabase` SQLite 檔 | **軟體缺陷 (Bug)** | §3.3 僅允許落盤於 `storage.local://@/` |
