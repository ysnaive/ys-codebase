# YSCB 2.0 下游專案 UX 規格書 (`downstream_ux_spec`)

> **定位**：面向 **下游消費專案開發者與下游 AI Agent** 的外部可觀測體驗唯一真理（SSOT），作為本批次全體子計畫（Phase 1 ~ Phase 4）之設計依據與驗收準則。  
> **建立日期**：2026-12-27  
> **關聯文件**：[R01_downstream_ux.md](./R01_downstream_ux.md)｜[discuss_downstream_ux_spec.md](./discuss_downstream_ux_spec.md)｜[plan.md](./plan.md)

---

## 0. 適用對象與全局不可退讓不變量

- **適用對象**：安裝並消費 YS-Codebase 2.0 生態系模組（`core`、`agents-workflow`、`agents-workflow-coding`、`ast`、`knowledge-db`、`vscode-support`、`gcp-support`、`gdrive-workspace`，以及選配 `dev`）的下游專案人類開發者、CI 管線與 AI Agent。
- **五大不可退讓不變量**：
  1. **熱路徑效能守恆**：乾淨狀態下的常規 CLI 指令（含熱派發與 `--help`）不得承擔全量模組掃描或網路開銷；指令前快路徑驗證嚴格收斂於 $O(1)$ 層級本地 `stat`（`<1ms`）。
  2. **輸出流純淨**：啟用 `--json` 時，`stdout` 永遠且僅輸出單一嚴格 JSON 物件；任何自動還原進度、漂移通知或事件診斷嚴格路由至 `stderr`（或遵循既定 `--json` 靜音契約）。
  3. **Fail-Closed 安全紅線**：安全組態或 `yscb.config.json` 損毀時，自動停用一切白名單與自動還原並收緊權限；高危旗標（`--ignore-sha256`、`--provider` 覆寫、`--force`）與跨工作區呼叫永不繞過 `GATED`；`CRITICAL` 永不繞過人類互動確認。
  4. **全模組微內核零領域偏見**：不僅止 `core` 微內核，**全倉所有模組（`core`、`agents-workflow`、`knowledge-db`、`vscode-support`、`ast`、`gcp-support`、`gdrive-workspace`、`dev` 等）皆嚴格遵守零領域偏見**——任一模組不得硬編碼非直接相依或選配模組之名稱、路徑或領域假設；一切跨模組健康檢查、組態整合、技能提示與自動同步一律經 Contributes 2.0 擴充點、顯式 `manifest.dependencies` 或標準系統事件解耦協作。
  5. **無靜默失敗**：背景同步、事件驅動重釋出、認證暫停、沙盒熔斷與衍生依賴降級，皆須對人類終端、狀態指令或 `yscb doctor` 留存可追蹤之顯性狀態與可執行修復指引。

---

## 1. Day-0 進場體驗契約（Clone / Init / 首次就緒）

### 1.1 全新空白專案初始化（`python yscb.py init`）
- 空白工作區執行 `python yscb.py init` 免授權旗標完成 `.modules/core` 物化、`yscb.config.json` 與 `config/core/config.project.json` 建立，並印出清晰下一步引導（安裝模組、啟動 Daemon、執行 `yscb doctor`）。
- 若 `yscb.config.json` **已存在**（例如團隊成員剛 `git clone` 專案）且尚有已宣告之非 `core` 模組未物化：
  - `python yscb.py init` 完成 `core` 核驗後，直接引導（或依 `restore` 規則）以一條 `python yscb.py restore` 完成全模組與 `.venv` 物化；若直接跑任意業務指令（如 `python yscb.py ast find ...`），由 §2 指令前懶驗證自動觸發還原後無縫執行原指令。

### 1.2 `yscb restore` 常規化授權契約
- `yscb.config.json` 為團隊共識之專案級宣告檔；將本機非版控運行態（`.modules/`、`.venv/`）對齊 `yscb.config.json` 屬常規操作。
- `core` 於自身 `contributes/core.json` 內建 `gated_allow_rules` 條目 `core.restore_default`：
  - 正則：`^restore(?: --offline)?$`
  - 行為：`python yscb.py restore` 與 `python yscb.py restore --offline` 在健康工作區下自動降級視同 `[CONDITIONAL]`（人類、CI、AI Agent 皆免 `--approve=<token>` 直通）。
  - 紅線保留：`--ignore-sha256`、`--provider <override>`、`--force`、跨工作區呼叫與安全組態損毀場景仍維持 `[GATED]` 阻斷；專案亦可設 `security.allow_contributed_gated_rules = false` 全域收回。

### 1.3 模組安裝後 Onboarding 正確性契約
- 每個模組之 `manifest.json:onboarding` 所列指令必須皆為該模組真實可執行指令（修復 `gcp-support` 現存損毀範例 `yscb gcp-support status` $\to$ `yscb gcp auth status`，並補齊 `vscode-support` 與 `gdrive-workspace` 之 Day-0 最短步驟）。
- `dev check`（非 `--static-only`）新增強制規則，於編譯期對照 `CompileContractsOutput.tasks_index` 驗證 `onboarding` 指令前綴（支援模組正式名、別名、忽略 `<佔位符>` 與旗標），杜絕未來出貨失效範例。

---

## 2. 指令前懶驗證與自動還原契約（Lazy Pre-Command Verify & Auto-Restore）

### 2.1 雙觸發懶驗證閘門（`yscb.py` 宿主層）
為同時達成 **v1 開箱即用自癒** 與 **v2 熱路徑零退化**，於 `yscb.py` 導入基於本地印記檔 `yscb/.cache/core/env_verify_stamp.json` 之雙觸發懶驗證：

1. **印記檔結構（純標準庫 JSON，`<300B`）**：
   - `schema_version`: `1`
   - `host_config_mtime_ns`、`host_config_size`（`yscb.config.json`）
   - `modules_dir_mtime_ns`（`yscb/.modules/`）
   - `py_tag`（當前 Python 版本標籤，例如 `py311`）
   - `verified_at`（Unix epoch 浮點秒數）
2. **觸發條件**：
   - **快路徑命中（`<0.5ms`，3 次 `os.stat()`，0 網路、0 manifest 讀取）**：印記檔存在且 `host_config_mtime_ns`、`host_config_size`、`modules_dir_mtime_ns`、`py_tag` 全數相符，且 `(now - verified_at) < env_verify_interval_sec`（預設 `21600` 秒 = 6 小時）$\to$ 直接放行至 `core`。
   - **即時觸發（0 秒延遲）**：印記檔不存在（新 `git clone`／清快取）、`yscb.config.json` 異動（`git pull` 增減或升版模組）、`.modules/` 目錄異動、或切換 Python 版本（`py_tag` 變更）$\to$ 立即執行本地深度核驗。
   - **週期安全網（預設 6 小時）**：距上次核驗已滿 `env_verify_interval_sec` $\to$ 執行一次純本地深度核驗，補捉未改動頂層 `mtime` 之內部損毀（如 `.venv` 被刪或子目錄 `manifest.json` 竄改）。
3. **本地深度核驗內容（純本地、零網路、`~3-10ms`）**：
   - 核對 `yscb.config.json["installed_modules"]` 各模組於 `.modules/<mod>/manifest.json` 存在且 `version` 一致。
   - 核對宣告 `pip_dependencies` 之 Tier 1 模組，其對應 `py_tag` 之 `.venv/` 存在有效 `.yscb_env_meta.json`。
   - 全數通過：原子刷新 `env_verify_stamp.json`（更新 `verified_at`）並繼續執行原指令。
4. **偵測到漂移／缺損時之自動還原行為與防護欄**：
   - **豁免指令（絕不觸發自動還原，防遞迴與干擾診斷）**：`init`、`self-update`、`restore`、`install`、`update`、`remove`/`rm`、`purge`、`rollback`、`reload`、`doctor`、`status`、`env`、`daemon`、`-h`/`--help`、`--version`。
   - **組態控制（`core` 模組組態）**：
     - `env_verify_interval_sec: int = 21600`（`6hr`；設 `0` 表示每次皆做本地深度核驗；設 `-1` 關閉週期重驗但仍保留 `yscb.config.json` 異動即時核驗）。
     - `auto_restore_on_drift: bool = True`（設 `False` 時停用自動還原，退回錯誤提示／漂移告警模式）。
   - **自動還原執行與 Fail-Closed**：當 `auto_restore_on_drift=True` 且非豁免指令時，`yscb.py` 向 `stderr` 印出單行進度提示後委派 `.modules/core` 執行標準 `restore`（嚴格走 `core.restore_default` 與 Core 安全守門；若安全組態損毀或專案關閉 `allow_contributed_gated_rules`，Core 自動 Fail-Closed 拒跑並回報修復指引，絕不繞過）。還原成功後刷新印記檔並**接續執行使用者原指令**；若還原失敗（如離線且無鏡像）則明確報錯並給出 `remediation`（如 `python yscb.py restore --offline`），絕不以舊碼靜默續跑。
   - **交易聯動刷新**：`core` 完成 `install`/`update`/`restore`/`reload`/`env repair` 後主動刷新或失效印記檔，確保下次指令立即進入快路徑。
   - **未知頂層指令早退補檢**：即使關閉 `auto_restore_on_drift` 或自動還原被安全策略攔截，CLI 路由遇未知頂層指令時仍必檢 `installed_modules`，若該指令對應未物化模組，須在錯誤 `remediation` 明示 `Module '<mod>' is declared in yscb.config.json but not materialized locally. Run 'python yscb.py restore' to sync.`。

---

## 3. 日常協作與自動同步契約（`git pull` / 組態變更 / Daemon 補追 / `aw` & `vscode`）

### 3.1 Core Daemon 開機離線漂移補追（零領域偏見）
- **持久化基線**：Core Daemon 於 `yscb/.cache/daemon/offline_sync_fp.json` 記錄最後一次已知健康狀態下之合併雜湊（涵蓋 `yscb.config.json`、`yscb.config.local.json`、`yscb/config/`、`yscb/config.local/` 與 `yscb/.modules/` 清單指紋）。
- **開機補追觸發**：Daemon 完成啟動進入 `startup_catchup` 階段時，計算當前磁碟合併雜湊並與快取檔比對：
  - 若**雜湊一致** $\to$ 0 事件、0 喚醒、直接結束。
  - 若**快取檔不存在（首次開機）或雜湊不一致（離線 `git pull`／手改組態／離線安裝）** $\to$ 先更新快取檔，再於背景排程發射單次 `CONFIG_CHANGED_EVENT`；由已訂閱模組（如 `agents-workflow`、`vscode-support`）自行依其 `auto_sync` 開關與短迴路指紋決定是否落盤（內容未變則 0 寫入）。
- **在線熱感知**：Daemon 在線時續由既有 `PollingDirectoryWatcher` 監聽 `config/` 異動發射 `CONFIG_CHANGED_EVENT`；搭配 §2 懶驗證閘門，即使 `git pull` 升級模組版號，下次指令先觸發 `restore`（經 `QUIESCE` 安全同步／停舊 Daemon），杜絕 Daemon 持續服務舊碼。

### 3.2 `agents-workflow` 髒檢測與自動重釋出契約
1. **統一 `auto_sync` 開關（完全對齊 `vscode-support`）**：
   - `AwConfig` 新增 `auto_sync: bool = True`（預設開啟）。
   - 無論是否首次發布（不以 `release_manifest.json` 存在與否設限），當收到 `CONFIG_CHANGED_EVENT`（含 Daemon 開機離線補追）或 `WORKSPACE_RELOADED_EVENT` 時，只要 `auto_sync=True` 即自動透過 `RELEASE_LOCK` 執行短迴路檢查與重釋出；`auto_sync=False` 時則跳過自動寫盤，改由唯讀過期探針告警。
2. **禁止事件吞錯與錯誤持久化**：
   - `_rematerialize_on_event()` 必檢 `ReleaseReport.ok`；失敗時以 `ctx.logger.error` 記錄摘要、將最後一次失敗診斷持久化至 `cache://agents-workflow/last_release_status.json`，並拋出 `YscbError` 使前景 `event_diagnostics` 與 Daemon `recent_background_errors` 明確留痕。
   - 發布成功時清除 `last_release_status.json` 內之錯誤態。
3. **純唯讀過期探針（`check_release_freshness(ctx)`）與指紋補強**：
   - 從 `_try_short_circuit_release()` 抽離純唯讀 `check_release_freshness(ctx)`（0 寫盤、0 鎖競爭），回傳 `fresh | stale | missing | error_last_release` 與原因清單，供 `aw status`、`aw plan status`、`yscb doctor` 與 `aw release --dry-run` 共同復用。
   - **指紋補洞**：`_collect_source_uris()` 補收 `module://agents-workflow/locales/{aw_cfg.language}.json`；短迴路檢查補驗動態 `agents-workflow/readonly` 與 `.gitignore` 託管段一致性。
   - **防重複寫入與防標記損毀**：`aw target add/set/remove` 消除「先發 `CONFIG_CHANGED_EVENT` 又手動重釋出」的雙重執行；`_inject_managed_block()` 偵測到 `BEGIN` 與 `END` 標記不成對時改回明確結構化錯誤（附修復指引），嚴禁重複插入託管區塊。

### 3.3 `vscode-support` 同步與漂移契約
- 事件處理器（`on_config_changed`、`on_workspace_reloaded`）必檢 `report.ok`，失敗時記錯並上報，不再靜默略過。
- `vscode status` 修正兩大失真：① 移除誤導性 `[DRY-RUN]` 標籤（區分 `STATUS` / `DRY-RUN` / `SYNC` 渲染模式）；② 實際比對 `module://vscode-support/assets/extension/dist/extension.js`、預期 `.vscode/settings.json` 託管段、JSON Schemas 與 SDK stubs 雜湊，明確回報 `drifted=True`（含擴充目錄缺失告警）與單行修復指令 `python yscb.py vscode sync`。
- 首次物化 `.vscode/extensions/yscb-vscode/` 時於終端印出一次性「Install Workspace Extension」啟用指引。

---

## 4. 統一健康檢查與可觀測性契約（`yscb doctor` / `health_checks` / `status` / CLI）

### 4.1 Core 第 5 內建擴充點：`health_checks`（Contributes 2.0）
- 宣告於 `core_builtin_extension_points()`，採 `MergeStrategy.BUCKET_BY_DONOR`，Payload 型別嚴守 Domain 1 純基礎契約（不引入上層依賴）：
  - `task_id: str`（必須歸屬捐贈模組自身 `task_id.module_id == donor_id`，且目標任務必須為 `SecurityTier.SAFE`、`interactive_tty=False`、`mutation_scope=NONE`）
  - `label: str`（人類可讀檢查名稱）
  - `supports_remote: bool = False`（是否支援 `--remote` 旗標進行選配遠端檢查）
  - `timeout_sec: float = 5.0`（單項探針逾時上限）
- 每個探針任務回傳標準化結構 `HealthCheckResult`：
  - `status`: `"ok" | "warn" | "action_required" | "error"`
  - `summary`: 單行精要說明
  - `items`: 細項列表（每項含 `code`、`severity`、`message`、`remediation_cmd`）
- **本批次全下游模組皆註冊自身 `health_checks`**（於各模組 `contributes/core.json`）：`agents-workflow`、`vscode-support`、`ast`、`knowledge-db`、`gcp-support`、`gdrive-workspace`（以及安裝時之 `dev`）。

### 4.2 統一健康總覽指令：`python yscb.py doctor`
- **屬性**：`SecurityTier.SAFE`、`DispatchMode.HYBRID`、支援 `--json`、`--remote`、`--strict`，加入 `_DRIFT_NOTICE_SUPPRESSED_TASKS` 避免重複輸出尾端漂移字樣。
- **兩階段安全執行**：
  1. **Phase 1（零 Worker 靜態體檢）**：核驗 `module_drift`、`EnvHealthProbe.check_quick`（全部 Tier 1 `.venv`）、`uri` 掛載完整性、`contributes` 聚合健康、Daemon 在線態／`spawn_probe` 沙盒熔斷態／`degraded_modules`／`recent_background_errors`，以及 `UpdateChecker` 本地快取之 `yscb.py` 漂移與可用更新（`--remote` 時額外允許刷新遠端檢查）。
  2. **Phase 2（受控模組探針並發聚合）**：僅針對 Phase 1 判定健康且非降級之模組，以 `allow_conditional=False` 與單項 `timeout_sec` 並發呼叫其 `health_checks` 探針（壞 `.venv` 或降級模組直接標記 `skipped (env/module unhealthy)`，絕不觸發雪崩錯誤）；跨工作區調用時依既有隔離規範脫敏實體路徑。
- **輸出與退出碼契約**：
  - 人類模式：按嚴重度彙整 `[ERROR]` / `[ACTION_REQUIRED]` / `[WARN]` / `[OK]`，文末去重彙整可直接貼上執行的 `Recommended Fixes` 指令清單。
  - `--json` 模式：標準單一 JSON `TaskOutcome`，攜帶完整結構化探針結果與修復清單。
  - 退出碼：預設僅含任一 `error` 時回傳 `1`，否則回傳 `0`；附 `--strict` 時含任一非 `ok`（`warn`/`action_required`/`error`）即回傳 `1`。
- **`context-init` 技能整合**：更新 `agents-workflow` 的 `context-init` 技能，以 `python yscb.py doctor`（搭配 `aw plan status`）取代原先串行多支狀態查詢指令，減少 AI Agent 啟動輪次與上下文噪音。

### 4.3 `yscb status`、CLI 錯誤診斷與退出碼對齊
1. **`yscb status` 與 `yscb daemon status` 補齊黑箱指標**：
   - `yscb status` 補揭露 Tier 1 `.venv` 健康摘要（`healthy/broken` 計數與異常模組名）、`spawn_probe` 沙盒熔斷狀態（`auto_spawn: paused (reaped=N)`）與 `degraded_modules` 數量，必要時提示 `Run 'python yscb.py doctor' for details.`。
   - `yscb daemon status` 補揭露 `spawn_probe` 熔斷資訊。
2. **人類終端診斷可見性**：`_render_human_outcome()` 遇非空 `outcome.event_diagnostics` 或 `outcome.teardown_diagnostics` 時，於 `stderr` 精簡印出警告行（不污染 `stdout`，不影響 `--json`）。
3. **未知指令退出碼對齊規格書**：`_raise_unknown_command_error()` 改拋 `ErrorCode.TASK_NOT_FOUND`（映射退出碼 `3`，對齊 `docs/core/reference.md` §1.2 與 `docs/core/spec.md` §1.3）。
4. **進度與修復提示補齊**：`yscb.py` 自癒下載 `core` 與 `OfflinePackageEngine._ensure_tier1_envs` 建置 `.venv` 期間於 `stderr` 輸出分段進度；`quiesce_online_daemon` 逾時、`daemon stop` 逾時與 `TRANSPORT_LOST` 補齊具體 `remediation`。

---

## 5. 各下游模組專屬 UX 與防呆契約

| 模組 | 外部可觀測 UX 改善契約 | 註冊 `health_checks` 探針重點 |
| :--- | :--- | :--- |
| **`agents-workflow` & `agents-workflow-coding`** | ① `aw status` / `aw plan status` 顯示唯讀發布新鮮度（若過期或上次事件重釋出失敗，附明確修復指令）；<br>② 單一開放計畫且未設 `active_plan.json` 時自動解析該計畫（免多跑 `set-active`；多於 1 個開放計畫仍報錯引導選擇）；<br>③ `ANTI_TAMPER` 退回補填 `frontier_outputs / guides / skills`；`plan resume` 門禁失敗保留結構化 `line` 與 `fix_hint`；<br>④ 修復 `builtins_plan_hooks` 不存在的 `aw.discuss prepare` 提示；`coding` 門禁 Fix Hint 將 `aw.template://` 轉為專案相對實體路徑；<br>⑤ Orphan Target 報錯附帶 `python yscb.py aw target remove <id>` 提示；多宿主並聯 `divergences` 輸出非阻斷警告。 | 呼叫唯讀 `check_release_freshness(ctx)`，回報 `missing` / `stale` / `error_last_release`、Orphan Target 與 `python yscb.py aw release` 修復指令。 |
| **`vscode-support`** | ① 修正 `vscode status` 渲染模式與真實漂移比對（詳 §3.3）；<br>② 事件重釋出檢查 `report.ok` 並上報失敗；<br>③ 首次物化本地擴充目錄時印出一次「Install Workspace Extension」引導。 | 呼叫唯讀漂移比對，回報擴充 bundle / `settings.json` / schemas / stubs 漂移或擴充目錄缺失，附 `python yscb.py vscode sync`。 |
| **`ast`** | ① 維持 `auto_sync_max_dirty_files = 5` 與零空間不建庫契約；當 `db_exists=False` 且超閾值時，改印明確橫幅 `[INDEX NOT BUILT: <M> files; run 'python yscb.py ast sync' or pass --sync]`（與普通過期告警明確區分）；<br>② `ast status` 於 `db=missing` 或 `stale=True` 時輸出修復指令；<br>③ 開啟 `index.db` 遇 `STORAGE_CORRUPT` 時於 `remediation` 明示 `python yscb.py ast clean`。 | 唯讀檢核空間設定、DB 存在性與過期檔數（絕不觸發建庫），回報 `db_missing` / `stale` / `no_spaces` 與 `python yscb.py ast sync`。 |
| **`knowledge-db`** | ① `docs check` 串接 `AST_CATCH_UP_SYNC_REF` 失敗時，在輸出明確附帶警告（禁止靜默退回舊 AST 世代）；<br>② `kdb status` 顯示空間同步態與過期修復提示（`python yscb.py kdb docs check`）；<br>③ 若存在自訂文檔空間未納入 `ast` 導致 `bg_sync` 無法觸發，於 `kdb status` 與 `doctor` 提示。 | 唯讀檢核 DB 存在性、託管文檔空間水位與上次檢核狀態，回報 `stale` / `unwatched_doc_space` 與修復指令。 |
| **`gcp-support`** | ① 修正 `manifest.json:onboarding` 為真實指令 `yscb gcp auth status` 與 `yscb gcp auth login`；<br>② `auth status` 依 `(client_configured, credentials_present, missing_scopes)` 分級輸出明確操作指引（含 Desktop OAuth JSON 取得提示與 `fresh=False` 可自動刷新說明）；<br>③ `--no-browser` 模式明確告知瀏覽器跳轉 `127.0.0.1:1` 顯示連線失敗屬正常現象，複製完整網址列貼回即可；偵測無頭環境（無 `DISPLAY`/SSH/容器）時於互動提示優先建議 `--no-browser`。 | 純本地核驗 `client_secret`、`credentials.json` 存在性與各模組貢獻之 `oauth_scopes` 覆蓋率，回報 `action_required` 與 `python yscb.py gcp auth login`。 |
| **`gdrive-workspace`** | ① `StatusOutput` 與 `WatchOutput` 揭露 `watch_paused_reason`（不再於 `_watch_auth_paused=True` 時誤報正常監聽）；<br>② 透過訂閱 `CONFIG_CHANGED_EVENT`（由 Core 監聽 `config.local://gcp-support/credentials.json` 跨行程自然觸發）與輪詢低頻比對憑證指紋，於使用者重跑 `yscb gcp auth login` 後自動清除 `_watch_auth_paused` 恢復背景同步；<br>③ `watch on` 前置健檢 Daemon 在線、`root_folder_id` 綁定與憑證狀態並輸出明確警告；<br>④ `/gdws_sync` 0 opt-in 檔時於 `init`/`status`/`sync` 提示設定 `config://core/contribute.json`；<br>⑤ `StatusOutput` 衝突項補齊 `remediation` 並於離線模式標註 `pending_pull (offline, pass --remote to check)`。 | 純本地核驗 `root_folder_id` 綁定、`/gdws_sync` opt-in 檔數、`watch_paused_reason` 與本機衝突數（`--remote` 時可選查遠端），附精確修復指令。 |
| **`dev`（選配）** | ① 非 `--static-only` 下之 `dev check` 驗證 `manifest.json:onboarding` 指令前綴必須存在於 `CompileContractsOutput.tasks_index`；<br>② 同步支援 `health_checks` 擴充點檢查與 `KNOWN_RULE_IDS` 登記。 | 選配註冊簡易開發空間健康檢查（如檢測殘留契約檔或未建置模組警告）。 |

---

## 6. 預期行為 vs. 軟體缺陷（Bug）判定總表

| 下游可觀測場景 | 預期行為 | 軟體缺陷（Bug） |
| :--- | :--- | :--- |
| 新成員 `git clone` 後直接執行 `python yscb.py ast outline ...`（預設組態） | `yscb.py` 偵測印記缺失 $\to$ `stderr` 印進度並委派 `core restore` 還原模組與 `.venv` $\to$ 刷新印記 $\to$ 無縫完成原 `ast outline` 指令 | 炸出 `Unknown command 'ast'` 且完全不提 `yscb.config.json` 或 `restore` |
| 乾淨狀態下連續執行常規指令（距離上次核驗 `< 6hr` 且無檔案異動） | `yscb.py` 僅做 3 次本地 `os.stat` 命中印記快路徑（`<1ms`）直接派發 | 每條指令重讀全部 `.modules/*/manifest.json` 或連網查驗 |
| 隊友 `git pull` 升級模組版號後執行業務指令（啟用 `--json`） | `yscb.py` 偵測 `yscb.config.json` 異動 $\to$ `stderr` 輸出自動還原過程 $\to$ `stdout` 僅輸出單一嚴格 JSON 結果 | `stdout` 混入非 JSON 還原訊息，或以舊版模組靜默執行完才於尾端告警 |
| 安全組態 JSON 損毀或專案設 `allow_contributed_gated_rules = false` 時跑 `yscb restore` | Fail-Closed 退回 `GATED` 要求 `--approve=<token>` / 人類確認；自動還原同步退讓不繞過 | 繞過安全檢查強行執行還原 |
| 離線編輯 `yscb/config/agents-workflow/` 後重啟 Daemon（`auto_sync=true`） | Daemon 開機比對離線雜湊偵測變更 $\to$ 發射 `CONFIG_CHANGED_EVENT` $\to$ `aw` 自動重釋出；若編譯失敗則記錯並留痕於 `doctor` / `aw status` | Daemon 啟動後無感知，磁碟永久停在舊版技能與規則，或編譯失敗被靜默吞掉 |
| 執行 `python yscb.py gcp auth login` 重新授權後，線上 Daemon 之 `gdrive-workspace` 監視 | Daemon 偵測 `config.local://gcp-support/credentials.json` 異動發射 `CONFIG_CHANGED_EVENT` $\to$ 自動解除 `_watch_auth_paused` 恢復背景同步 | `_watch_auth_paused` 永久鎖死且 `status` 仍顯示正常監聽 |
| 執行 `python yscb.py doctor`（預設無 `--remote`） | 0 網路請求、壞 `.venv` 模組不崩潰（標記 error/skipped）、文末列出可直接執行的 `Recommended Fixes`，全綠回 `0`、有 `error` 回 `1` | 觸發網路請求逾時、喚醒壞 `.venv` 直接崩潰中斷報告，或僅有 `warn` 即回非零退出碼 |

---

## 7. 明確排除邊界（Out-of-Scope）

以下項目經確認**嚴格排除於本批次之外**，不納入子計畫亦不得於實作期順手擴張：
1. **VS Code 跨模組視覺整合**：不為 `ast`、`knowledge-db`、`gcp-support`、`gdrive-workspace` 新增 `contributes/vscode-support.json` 側邊欄視圖、狀態列或 Problems 面板（留待後續 `vscode-support` 專項處理）。
2. **阻塞式 `pre_cli_dispatch` Veto 鉤子**：不仿照 v1 在 `core` 新增全域 `pre_cli_dispatch` 執行期自動寫盤攔截。
3. **獨立 Lockfile（`yscb.lock`）**：維持 `yscb.config.json` 作為專案級宣告與鎖定載體，不引入雙鎖檔體系。
4. **`ast` 預設自動全量建庫**：維持 `auto_sync_max_dirty_files = 5` 與零空間不建庫不變量，僅改善訊息區分與修復提示。
5. **跨大版本自動升級／非同步遠端背景更新**：`UpdateChecker` 維持被動節流探測與 `--remote` 按需檢查，不自動修改 `yscb.config.json` 升版。
6. **恢復 `gdrive-workspace` `gdws` 縮寫別名**：遵循既定決議維持完整指令名 `gdrive-workspace`。
