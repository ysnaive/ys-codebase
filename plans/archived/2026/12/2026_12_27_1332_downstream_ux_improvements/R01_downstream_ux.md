# 專題調研與分析報告 (Research Report)

> **調研主題**：YSCB 2.0 下游專案 UX 提升與自動化防呆／自癒機制評估  
> **建立日期**：2026-12-27  
> **狀態帳本**：[plan.md](./plan.md)  

> **三步實質章節紀律**：本報告三節 1:1 對應 `aw.research-frame`（`§1` 問題界定）→ `aw.research-analyze`（`§2` 廣域盤點、深度實證剖析與反向反詰）→ `aw.research-conclude`（`§3` 結論收斂與拍板）。

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：
  YS-Codebase 2.0 已完成 Core 2.0 微內核、全標準模組（`core`、`dev`、`ast`、`agents-workflow`、`agents-workflow-coding`、`knowledge-db`、`vscode-support`、`gcp-support`、`gdrive-workspace`）遷移與效能打磨。然而在從 v1（`legacy/1.x`）重構至 v2（`core_v2`）的過程中，為落實零匯入熱派發（`<100ms`）、4×3 權限守門（`SAFE`/`CONDITIONAL`/`GATED`/`CRITICAL`）與微內核零領域偏見，部分 v1 的「開箱即用自動化體驗」（如指令前自動核驗並同步環境、`agents-workflow` 自動髒檢測重釋出）被刻意移除或降級為事件驅動，導致下游消費專案在 **Day-0 初始化（`git clone` / `init`）→ Day-1 日常使用與協作（`git pull` / 切分支 / 修改組態）→ Day-2 故障排查與恢復** 三階段出現明顯體感摩擦與靜默過期風險。
  本次調研目標為：**實證盤點 v1 與 v2 下游 UX 機制落差與各模組現行痛點，並在嚴守 Core 2.0 架構紅線前提下，提出分級可行之改善藍圖**。

- **調研範疇與約束條件**：
  - **多面向正交分片清單（4 路盲眼探索 + 1 路 Devil's Advocate 反方查驗）**：
    1. **分片 A（`legacy/1.x` 考古）**：`yscb.py`、`core`、`server`、`agents-workflow`、`ast`、`knowledge-db`、`vscode-support`、`gdrive-support`、`dev` 在 v1 的所有自動化防呆／自癒機制與歷史代價。
    2. **分片 B（`core_v2` 基座與 CLI）**：`yscb.py` 與 `yscb/source/core/` 之 Day-0 進場、指令前核驗、Daemon 生命週期、CLI 錯誤呈現與既有 Hook／擴充點地基。
    3. **分片 C（`agents-workflow` 生態）**：`agents-workflow` + `agents-workflow-coding` 之發布指紋、事件重釋出、離線補追、多宿主投影與計畫操作摩擦。
    4. **分片 D（下游功能模組與跨模組聯動）**：`vscode-support`、`ast`、`knowledge-db`、`gcp-support`、`gdrive-workspace`、`dev` 之安裝級聯、自檢過期偵測、憑證／監聽恢復與統一健康檢查缺口。
  - **硬性架構約束（非談判紅線）**：
    - 嚴守 Core 2.0 單向 6-Domain DAG 與零領域偏見（Core 嚴禁硬編碼呼叫領域模組）。
    - 嚴守 `--json` 單一輸出流紀律（零 stderr 污染）、`FastHotCliSession` 零匯入熱路徑預算（`<100ms`）、`virtiofs` 低 I/O 友善性與 `Honest-but-Buggy` Fail-Closed 安全邊界（不放寬 `GATED` 高危旗標、不引入阻塞式 `pre_cli_dispatch` Veto 鉤子）。
  - **非目標邊界**：本次調研純唯讀零生產變更；不涵蓋母倉上游專屬開發流程重構（如 `dev release` 發布管線，已另列 Roadmap）。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 廣域對照：v1 (`legacy/1.x`) vs v2 (`core_v2`) 下游自動化機制落差總表

| 下游 UX 能力面向 | v1 (`legacy/1.x`) 實作機制與代價 | v2 (`core_v2`) 現況與具體落差 | 體感影響 |
| :--- | :--- | :--- | :---: |
| **指令前環境核驗與自癒** | `yscb.py::_auto_bootstrap_and_restore_if_needed`（`L1358-1427`）：每次指令前驗 `core` 與全部 `installed_modules` 版本，缺漏即同步觸發 `core restore`。<br>*代價*：不驗 `.venv`；單檔膨脹 1577 行；每條冷指令同步 I/O 與阻塞下載。 | `yscb.py::_ensure_deterministic_core_present`（`L2172-2246`）**僅自癒 `core`**；其餘模組漂移降為「執行**後**」stderr 提醒（`entrypoint.py:1948-1966`）。<br>*落差*：`git clone` 後直跑 `yscb ast/aw` 提早炸 `Unknown command`（漏報漂移）；`git pull` 升版後會先跑舊碼；`--json` 全靜音；`.venv` 損毀不在 `status` 揭露。 | **極高** |
| **`aw` 自動髒檢測與重釋出** | `scripts/hook.core.py::on_pre_cli_dispatch` + `ensure_jit_release`（`publisher.py:1547-1606`）：每條指令前 5s 桶快取 + 指紋/檔案/託管標記短路自癒；另掛 `on_reload`。<br>*代價*：冷指令條條貫穿 stat/讀檔；唯讀指令帶寫盤副作用。 | 改為事件驅動（`CONFIG_CHANGED` / `WORKSPACE_RELOADED`）+ Daemon `PollingDirectoryWatcher` + 更強之 `_try_short_circuit_release`（`releaser.py:356-460`）。<br>*落差*：**離線編輯／`git pull`／Daemon 開機零補追**；`_rematerialize_on_event`（`module_entry.py:177-182`）**靜默丟棄 `ReleaseReport(ok=False)`**；無唯讀過期探針（`--dry-run` 繞過短路跑全量編譯）。 | **極高** |
| **IDE 投影自動同步與漂移感知** | `vscode-support` 掛 `on_env_synced`/`on_reload`/`on_remove` + 2s 指紋快取；寫回 JSONC 丟註解。 | 保留 `auto_sync=true` + 事件訂閱 + 無損 JSONC 編輯 + TS 端雜湊變動重載提示（優於 v1）。<br>*落差*：同樣缺離線／開機補追；`vscode status`（`workspace_sync.py:188-249`）**誤印 `[DRY-RUN]` 且完全不比對模組新 bundle、預期 `settings.json` 或 stubs 漂移**；首同步不提示點擊「Install Workspace Extension」。 | **高** |
| **常駐 Daemon 熱更新與自癒** | `ModulesWatcher` 輪詢 `.modules/` 分流自重啟/重建 Worker；`daemon_probe` 實證收割熔斷；閒置 RSS 洩漏回收。<br>*代價*：多執行緒 pipe + `os._exit(0)` 極脆弱；沙盒噴巨大 `[BLOCKER]` 橫幅。 | 內核內建 `WorkspaceDaemon`、`SingleFlightDaemonSpawner`、`.modules/core` SHA-256 自退出、`orphan_mods` 驅逐（架構遠勝 v1）。<br>*落差*：`spawn_probe.json` 沙盒熔斷對 `status`/`daemon status` **完全黑箱**；`git pull` 改 `yscb.config.json` 模組版號時線上 Daemon 續跑舊碼；`yscb reload` 與 `yscb daemon reload` 語意重疊。 | **高** |
| **AST / KDB 查詢期同步與自癒** | `ast` 查詢期 `ensure_jit_synced` 無條件全量建庫/補差；`kdb` 忙碌退避降級純 BM25。<br>*代價*：冷查阻塞數十秒。 | `ast` L0 零鎖直掃、L1 小異動（`<=5` 檔）自動追平；`kdb docs list/check` 自動追平。<br>*落差*：`ast` 空庫（`db_exists=False`）與 `>5` 檔僅印泛用 `[STALE SNAPSHOT]` 並回 0 符號，易誤判；`kdb docs check` 串接 AST 失敗靜默退舊水位；衍生 DB 損毀無 `clean` 導引。 | **中** |
| **跨模組統一健康感知與 Onboarding** | 安裝新模組自動列印隨包手冊與選配建議卡；但無統一 `doctor` 彙整。 | 安裝時會渲染 `manifest.json:onboarding`，但 **`dev check` 未驗證指令真實存在**（`gcp-support` 出貨損毀指令 `yscb gcp-support status`）；無 `yscb doctor` / `health_checks` 擴充點，需記憶 8~10 條 `status` 指令逐一排查。 | **高** |

> **業界成熟先例對照（Zero-Friction Fast-Path 原則）**：`uv`、`Cargo`、`mise` 與 `Bazel` 處理下游環境漂移的共識為 **「快路徑唯讀指紋驗證（`<10ms`），髒態分層處置（錯誤路徑自動診斷、顯式或背景受控同步、絕不在純唯讀查詢內暗改受版控檔）」**。對照之下，v1 過度偏向「指令前全域同步攔截」，犧牲了冷路徑效能與唯讀純淨度；v2 雖建立了優秀的零匯入快路徑與事件匯流排，卻在**「離線漂移補追」、「錯誤路徑診斷」與「統一健康聚合」**三處留白，導致體感倒退。

---

### 2.2 深度實證剖析（一）：Core 2.0 進場、環境漂移與 CLI / Daemon 體驗缺口

1. **Day-0 `git clone` 進場斷層與未知指令漏報漂移（`yscb.py:1766-1777`、`entrypoint.py:1358-1372,1948-1966`、`parser.py:666-679`）**：
   - 新成員 `git clone` 已含 `yscb.config.json`（宣告 `core` + `ast`/`aw`/`kdb`）的專案後：
     - 跑 `yscb init` 僅還原 `.modules/core`，不會提示尚有缺失模組待 `restore`。
     - 直跑 `yscb ast ...` 或 `yscb aw ...` 時，`yscb.py` 靜默補好 `core` 後交給 CLI 路由；因 `.modules/<mod>/tasks.index.json` 缺失，`_raise_unknown_command_error` 直接拋 `CODEC_VALIDATION_FAILED`（退出碼 `2`，且與 `docs/core/reference.md` §1.2 規格書載明未知指令回退出碼 `3` 不符）並提早返回，**完全跳過尾端 `_maybe_emit_module_drift_notice`**，不告知使用者該模組已在 `yscb.config.json` 中宣告且應執行 `yscb restore`。
2. **`yscb restore` 的 Day-0 / `git pull` 權限摩擦牆（`system_pkg_ops.py:1026-1033`、`entrypoint.py:1430-1454`）**：
   - `core.restore` 屬 `SecurityTier.GATED` + `COLD_ONLY`，團隊 `git pull` 升級模組後，AI Agent 同步版控釘選版本需走兩輪 `--approve=<token>`。雖然 Core 2.0 已提供 `security.gated_allow_patterns` / `gated_allow_rules` Fail-Closed 正則白名單，但預設範本與文件未提供下游安全白名單範式（如 `^restore(?: --offline)?$`）。
3. **環境異常與背景診斷對人類終端黑箱（`entrypoint.py:676-734`、`system_pkg_ops.py:647-682,917-953`、`spawn_probe.py:221-247`）**：
   - **人類模式靜默吞棄診斷**：`_render_human_outcome` 僅輸出 `value` 或 `error`，完全忽略 `outcome.event_diagnostics` 與 `outcome.teardown_diagnostics`（僅 `--json` 輸出），導致事件訂閱（如 `aw` / `vscode` 自動重釋出）失敗時人類終端零感知。
   - **Tier 1 `.venv` 損毀在 `yscb status` 隱形**：`workspace_status` 僅印 `Venvs: <count>`，不檢查 `.venv` 就緒性（如更換 Python 次版導致 `py_tag` 失配或 `.venv` 被刪），須等到實際叫用模組才炸 `worker_crashed` / `ENV_BUILD_FAILED`。
   - **沙盒背景收割熔斷黑箱**：當容器觸發 `spawn_probe.json` 的 `REAP_THRESHOLD = 2` 關閉 `auto_spawn` 時，`yscb status` 與 `yscb daemon status` 皆不揭露 `reaped_count` 或熔斷原因，開發者只感覺每條指令變慢卻無從排查。
4. **耗時冷操作缺乏進度反饋與關鍵控制面缺少 `remediation`**：
   - `yscb.py` 自癒下載 `core`（`L2172-2246`）與 `OfflinePackageEngine._ensure_tier1_envs` 執行 `pip install` 建置 `.venv`（`engine.py:1488-1512`）未接 `ctx.report_progress`，長耗時階段停在靜止提示。
   - `quiesce_online_daemon` 逾時、`daemon stop` 逾時、`TRANSPORT_LOST` 等錯誤未附帶 `remediation`（Fix Hint）。

---

### 2.3 深度實證剖析（二）：`agents-workflow` 髒檢測、自動重釋出與宿主投影缺口

Core 2.0 的 `agents-workflow` 其實已具備遠勝 v1 的純唯讀短迴路指紋引擎 `_try_short_circuit_release()`（`releaser.py:356-460`，校驗 `source_fingerprint`、`config_fingerprints`、`source_files` 與 2 秒 `racily_clean` + `entry_inject` 之 `disk_sha256`）並訂閱了 `CONFIG_CHANGED_EVENT`、`WORKSPACE_RELOADED_EVENT` 與 `MODULE_REMOVING_EVENT`（`module_entry.py:442-466`）。然而實證盤點暴露 5 個關鍵缺口：

1. **事件驅動重釋出靜默吞錯（`module_entry.py:177-182`、`releaser.py:483-494`）**：
   - `_rematerialize_on_event()` 呼叫 `materialize_workspace_bundle(ctx, force=False, dry_run=False)` 後**直接丟棄回傳的 `ReleaseReport`**；而編譯失敗時該函式回傳 `ReleaseReport(ok=False, errors=...)` 而非拋出例外，導致 Daemon 背景 `service.py:1419` `_record_bg_diags` 與前景 `event_diagnostics` 皆 0 紀錄，磁碟靜默停在過期產物。
2. **離線異動／`git pull`／Daemon 開機完全無補追（`service.py:1616-1650`、`space_sync.py:640-667`）**：
   - Core 的 `PollingDirectoryWatcher` 僅在 Daemon 在線時監看 `config/` 並發射 `CONFIG_CHANGED_EVENT`。若在 Daemon 離線時編輯 `yscb/config/agents-workflow/` 或 `git pull` 拉下新片段／組態，之後啟動 Daemon 時 `_consume_and_fire_post_boot_hooks()` 僅對 `core.watcher` 做 `startup_catchup=True`，**完全不會補檢離線期間的 `config/` 或 `.modules/` 漂移**。
3. **缺少唯讀過期探針與指紋盲區（`releaser.py:147-153,356-460`、`packaging_cli.py:194-205`）**：
   - `_try_short_circuit_release` 未抽離為純唯讀 `check_release_freshness(ctx)` 供 `aw status` / `plan status` / `yscb doctor` / VS Code 診斷查詢；現行 `aw release --dry-run`（`L424`）會直接繞過短迴路而強制跑完整雙階段編譯。
   - **指紋盲區**：`_collect_source_uris` 漏收 `module://agents-workflow/locales/{lang}.json`；短迴路未驗證動態 `agents-workflow/readonly` 與 `.gitignore` 託管段完好性；`_inject_managed_block`（`releaser.py:50-61`）遇缺 `END` 標記時會重複插入託管區塊而非報錯；`aw target add/set/remove` 先觸發 `CONFIG_CHANGED_EVENT` 又手動呼叫 `materialize`，導致單次指令重釋出兩次。
4. **未重釋出之實質風險與多宿主目標摩擦（`sdk.py:47`、`compiler.py:1487-1496,1668`、`plan_engine.py:1243-1297`）**：
   - 未重釋出時，Tier 1/2 規則與技能過期（`_filter_live_skill_hints` 依磁碟判定會誤藏新技能），Tier 3 若缺模板則 `agents-workflow` 內建鉤子靜默退回寬鬆字串檢查，而 `agents-workflow-coding` 11 支門禁直接 `FAIL [MISSING_TEMPLATE]`，行為分裂。
   - `AwConfig.release_targets` 預設硬編碼 `("antigravity",)` 且 `AGENTS.md` 受 Git 版控，不同宿主（如 `antigravity` vs `codex`）在同倉協作容易互蓋受版控入口檔；Orphan Target 直接阻斷整次發布且未提示 `aw target remove <id>`；`compiler.py:1668` 丟棄多宿主並聯 `divergences` 告警；`plan_engine.py` 輸出指引固定只取 `release_targets[0]`。
5. **日常計畫與門禁操作小摩擦（`plan_ledger.py:322-369`、`plan_engine.py:846-858,1098-1102`、`gates.py:347,1059`）**：
   - 僅有唯一開放計畫卻未設 `active_plan.json`（如換機或清快取）時仍硬報錯；`ANTI_TAMPER` 退回漏填 `frontier_outputs/guides/skills`；`plan resume` 門禁未過時拋錯壓成單行並丟失 `line`/`fix_hint`；`coding` 門禁部分 Fix Hint 暴露原始 `aw.template://` URI 而非相對實體路徑；`builtins_plan_hooks.py:254` 提示不存在的 `aw.discuss prepare` 指令。

---

### 2.4 深度實證剖析（三）：下游功能模組與跨模組聯動缺口

| 模組／面向 | 實證發現之具體 UX 缺口 | 精確證據座標 |
| :--- | :--- | :--- |
| **統一健康檢查 (`core`)** | 無統一 `yscb doctor` 或 `health_checks` Contributes 2.0 擴充點；開發者須記憶並逐一執行 8~10 支 `status`/`check` 指令，連 `yscb status` 亦漏報壞 `.venv`、`degraded_modules`、`recent_background_errors` 與 `UpdateChecker` 快取警告。 | `core/surface/bootstrap/system_pkg_ops.py:816-953`、`workspace_builtins.py:327-360` |
| **Onboarding 與 `dev check`** | `gcp-support/manifest.json:23` 出貨損毀指令 `"yscb gcp-support status"`（實際僅有 `yscb gcp auth status`）；`dev check` 僅驗非空字串未核對 `tasks.index.json`；`vscode-support` 與 `gdrive-workspace` 的 Day-0 前置步驟未反映在 `onboarding`。 | `gcp-support/manifest.json:22-24`、`dev/dev/checker.py:532-535`、`vscode-support/manifest.json:26-30` |
| **`vscode-support`** | `run_status` 僅驗 `.vscode/extensions/yscb-vscode/` 內部自洽，**完全未比對**模組新 `dist/extension.js`、`settings.json` 或 stubs 漂移，擴充目錄缺失時亦 0 警告；且固定傳 `dry_run=True` 導致終端誤印 `[DRY-RUN]`；`on_config_changed`/`on_workspace_reloaded` 未檢 `report.ok`；首次同步未印出「Install Workspace Extension」引導。 | `vscode-support/vscode_support/workspace_sync.py:188-249`、`sdk.py:255-276`、`module_entry.py:95-113` |
| **`ast`** | `db_exists=False`（初次空白 DB 或 `ast clean` 後）且納管檔數 `>5` 時，L1 查詢直接回 0 符號並印泛用 `[STALE SNAPSHOT]`，易讓新用戶誤認符號不存在；`ast status` 在 `stale=True` / `db=missing` 時缺修復指令；衍生 `index.db` 損毀僅印通用 `STORAGE_CORRUPT` 未提 `yscb ast clean`。 | `ast/ast_engine/engine.py:140-239`、`ast/sdk.py:979-993,1144-1148` |
| **`knowledge-db`** | `docs check` 串接 `AST_CATCH_UP_SYNC_REF` 失敗時靜默退回舊 AST 世代不告警；`kdb status` 缺過期判定與修復提示；自訂文檔空間若未重複註冊至 `ast`，背景 `bg_sync` 永遠不觸發（僅訂閱 `AST_INDEX_UPDATED_EVENT`）。 | `knowledge-db/knowledge_db/sync/coordinator.py:85-97`、`module_entry.py:352-399,765-791` |
| **`gcp-support`** | `auth status` 僅在 `missing_scopes` 非空時才印修復指令，缺 `client_secret` 或未登入（且尚無模組貢獻 Scope）時僅印 `ACTION_REQUIRED` 無下一步指引；`--no-browser` 未說明瀏覽器跳回 `127.0.0.1:1` 顯示連線失敗屬正常並須複製網址列；無頭環境須先苦等 Loopback 逾時才提示 `--no-browser`。 | `gcp-support/module_entry.py:106-121,248-259`、`oauth_loopback.py:173-186` |
| **`gdrive-workspace`** | 背景監聽遇 `ACCESS_DENIED` 設 `_watch_auth_paused = True` 後，**`status`/`watch` 完全不顯示暫停態**，且即使重跑 `yscb gcp auth login` 也**不會自動恢復**；`watch on` 不預檢 Daemon 在線、`root_folder_id` 綁定或 GCP 憑證；`/gdws_sync` 為 0 opt-in 檔時 `init`/`status`/`sync` 無引導；`StatusOutput` 漏印衝突 `remediation` 且離線未標註 `pending_pull` 未查遠端。 | `gdrive-workspace/module_entry.py:94-105,186-198,294-317,466-547`、`sdk.py:64-82,114-125` |
| **VS Code 視覺覆蓋率** | 全倉僅 `agents-workflow` 與 `vscode-support` 實作 `contributes/vscode-support.json`，`ast`/`kdb`/`gcp`/`gdrive` 在 VS Code 側邊欄與 Problems 面板零感知。 | `vscode-support/sdk.py:141-169` |

---

### 2.5 反向反詰：Devil's Advocate 契約與安全紅線查驗

針對 4 項最具架構影響力之候選方向，經獨立盲眼 Devil's Advocate 查驗既有 `docs/` 規格與 `tests/` 斷言，取得以下硬邊界裁決（**避免走回 v1 老路或破壞既有契約**）：

| 候選提案 | 裁決 | 實證反證座標與安全替代設計 |
| :--- | :---: | :--- |
| **P1(a)**：路由前插入全域 $O(N)$ 漂移／`.venv` 檢查 + `--json` 補印 stderr | `[CONDITIONAL]` | `_cli_e2e_suite.py:1506-1509` 硬斷言 `--json` 必靜音 `[Workspace Drift]`；`entrypoint.py:1303-1357` 為保護 `virtiofs` 熱路徑採單模組路由。<br>**安全設計**：維持正常熱路徑零額外前置掃描與 `--json` 零 stderr；**僅於「未知頂層指令早退路徑」與「Tier 1 `ENV_BUILD_FAILED` 路徑」**按需補跑本地漂移／`EnvHealthProbe.check_quick` 寫入 `ErrorDetail.remediation`。 |
| **P1(b)**：將 `core.restore` 降為 `CONDITIONAL` 或仿 v1 做 Day-0 自動全量 `restore` | `[REJECTED]` | `security_tier` 為任務級靜態屬性（`system_pkg_ops.py:1031`），降級將使 `--ignore-sha256`/`--provider`/`--force` 一併突破 `GATED` 與 Stage 1 跨倉防線（`gates.py:129-140`）；且 `restore` 會刪除未列模組、改寫 `yscb.config.json`（`engine.py:2040-2114`）並可能停殺 Daemon。<br>**安全設計**：維持 `core.restore` 為 `GATED`，直接透過既有 Fail-Closed `security.gated_allow_patterns` / `gated_allow_rules` 提供標準下游範式（`^restore(?: --offline)?$`），精準放行安全同步同時封殺高危旗標。 |
| **P2(a)**：修復 `_rematerialize_on_event` 吞錯 + Daemon `startup_catchup` 離線漂移補追 | `[CONDITIONAL]` | 修復 `aw`/`vscode` 事件處理器丟棄 `report.ok=False` 為 **`[VERIFIED_SAFE]`**。但 Core 嚴禁硬編碼呼叫領域模組且每次開機無條件廣播會喚醒全部 Tier 1 Worker。<br>**安全設計**：Core 僅於 `.cache/daemon/` 持久化 `config/` + `.modules/` 雜湊，**僅在偵測到真實離線漂移時**於 `startup_catchup` 發射 `CONFIG_CHANGED_EVENT`；同步為 `agents-workflow` 補上 `auto_sync` 開關（對齊 `vscode-support`）並嚴格保留 `_try_short_circuit_release` 短路。 |
| **P2(b)**：仿 v1 掛載全域 `pre_cli_dispatch` 自動重釋出 | `[REJECTED]` | `plans/roadmap/git_support_module_and_guardrails.md:31` 明文禁增阻塞式 `pre_cli_dispatch` Veto 鉤子；破壞 `docs/core/surface.md:107-115` 零匯入快路徑與唯讀 `SAFE` 契約。<br>**安全設計**：**徹底放棄 `pre_cli_dispatch`**；改由「純唯讀過期探針（入 `status`/`doctor`）」＋「Daemon 在線監視與開機離線漂移補追」＋「顯式修復指令」三者構成零污染閉環。 |
| **P3**：Core 新增第 5 內建擴充點 `health_checks` + `yscb doctor` | `[CONDITIONAL]` | `_cli_e2e_suite.py:2166` 硬斷言 `core` 擴充點集合為 4 項（須同步更新）；Domain 3 禁匯入 `execution`/`surface`；若直接 `HYBRID` 派發未篩選模組會引爆壞 `.venv` 或喚醒全倉 Tier 1 Worker。<br>**安全設計**：`BUCKET_BY_DONOR` + 純 Domain 1 DTO；分兩階段執行：① 零 Worker 靜態體檢（漂移、`.venv` 探針、`spawn_probe`、`contributes`、`degraded_modules`），② 僅對健康模組以 `allow_conditional=False` + 單項逾時並發呼叫 `SAFE` 探針（`--remote` 顯式 opt-in）。 |
| **P4(a)**：`ast` 於 `db_exists=False` 無條件自動建庫或調高預設 `auto_sync_max_dirty_files=5` | `[REJECTED]` | `ast/tests/test_l1_queries_and_cli.py:290-299` 與 `test_sdk_and_registry.py:232-237` 硬斷言 `auto_sync_max_dirty_files=5`（7 檔須判 stale）且零空間不得建庫；大倉唯讀查時全量建庫會鎖死數十秒。<br>**安全設計**：維持預設 `5`；區分 `[INDEX NOT BUILT: <M> files; run 'yscb ast sync' or pass --sync]` 與普通過期告警。 |
| **P4(b)**：`gcp auth login`（`COLD_ONLY`）發事件清線上 Daemon 之 `_watch_auth_paused` | `[REJECTED]` | `gcp-support.auth.login` 為 `COLD_ONLY`（`module_entry.py:209-210`），冷行程內 `ctx.emit()` 隨 `ColdTurnRunner` 結束銷毀，**絕不跨行程送達線上 Daemon**。<br>**安全設計**（零改 `core`）：Core `config_watch_roots` 已監聽 `config.local/`（`space_sync.py:644-661`），寫入 `config.local://gcp-support/credentials.json` 本就會在線上 Daemon 觸發 `CONFIG_CHANGED_EVENT`；`gdrive-workspace` 訂閱該事件或於輪詢低頻比對憑證指紋即可自動解除暫停。 |
| **P4(c)**：`dev check` 校驗 `manifest.json:onboarding` 指令真實性 | `[CONDITIONAL]` | 須同步修正 `gcp-support/manifest.json:23`、處理模組別名／`<佔位符>`／旗標前綴匹配、`--static-only` 略過，並更新 `dev/tests/test_checker.py:814`（`KNOWN_RULE_IDS` 數量斷言）。 |

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：
  1. **不應照搬 v1 的阻塞式「全域指令前 `auto-restore` + `pre_cli_dispatch` 自動重釋出」**：經實證與 Devil's Advocate 反查，該模式會直接破壞 Core 2.0 賴以立命的零匯入熱派發（`<100ms`）、`virtiofs` 低 stat 友善性、唯讀 `SAFE` 無副作用契約，以及 `GATED` 跨倉安全防線。
  2. **v2 體感倒退的真實根因不在架構缺失，而在四處關鍵「最後一哩路」斷鏈**：
     - **錯誤路徑失明**：`git clone` 後直跑未知指令提早退出漏報漂移；`yscb status` 隱蔽壞 `.venv`、`spawn_probe` 沙盒熔斷與 `degraded_modules`；人類終端丟棄 `event_diagnostics`／`teardown_diagnostics`；未知指令退出碼（`2`）與規格（`3`）不符。
     - **離線漂移無補追 + 事件吞錯**：`agents-workflow` 與 `vscode-support` 在事件處理器靜默丟棄 `ok=False`；Daemon 開機缺乏「比對持久化離線雜湊 → 僅於真實漂移時發射 `CONFIG_CHANGED_EVENT`」的零領域偏見補追機制；`aw` 缺少唯讀 `check_release_freshness` 與 `auto_sync` 開關，`vscode status` 誤印 `[DRY-RUN]` 且未驗真實漂移。
     - **跨模組無統一入口**：缺乏 `health_checks` 擴充點與 `yscb doctor` 彙整所有模組健康態與一鍵修復命令；`gcp-support` 出貨損毀的 `onboarding` 指令（`dev check` 缺防線）。
     - **模組跨行程／邊界體感摩擦**：`gdrive-workspace` 背景認證暫停對使用者隱形且重登入後不自癒；`ast` 初次空白庫與過期訊息混淆；`kdb docs check` 串接 AST 失敗靜默退回；`aw` 多宿主並聯與計畫操作提示細節缺失。

- **建議分階段改善藍圖（按「投報比 × 風險隔離」排序）**：

| 優先級 / 階段 | 核心改造項目 | 涵蓋模組 | 關鍵效益與架構安全保證 |
| :---: | :--- | :--- | :--- |
| **Phase 1 (P0)<br>止血與錯誤可見性** | ① 未知頂層指令早退補檢 `installed_modules` 漂移並寫入 `remediation`（含未知指令退出碼對齊規格 `3`）；<br>② 人類終端呈現 `event_diagnostics` / `teardown_diagnostics`；`yscb status` / `daemon status` 揭露壞 `.venv` 與 `spawn_probe` 熔斷態；<br>③ 修復 `aw._rematerialize_on_event` 與 `vscode` 事件吞錯；修 `gcp-support` 損毀 `onboarding` 並於 `dev check` 增規則防回歸；<br>④ 修復 `vscode status` 誤印 `[DRY-RUN]` 與真實漂移比對；修復 `gdrive-workspace` 揭露 `_watch_auth_paused` 並改由訂閱 `CONFIG_CHANGED_EVENT` / 憑證指紋自動復原。 | `core`, `agents-workflow`, `vscode-support`, `gcp-support`, `gdrive-workspace`, `dev` | **零架構破壞、純補齊既有契約與可見性**，立即根除「靜默失敗／黑箱過期／假報錯」。 |
| **Phase 2 (P1)<br>離線漂移補追與 `aw` 髒檢測閉環** | ① Core Daemon 於 `.cache/daemon/` 持久化 `config/` + `.modules/` 雜湊，僅於開機偵測到**真實離線漂移**時觸發 `startup_catchup` 廣播 `CONFIG_CHANGED_EVENT`；<br>② `agents-workflow` 抽離純唯讀 `check_release_freshness(ctx)`（補齊 `locales/{lang}.json` 與動態空間完整性、修復 `_inject_managed_block` 缺 `END` 重複插入與 `target` 雙重觸發）、新增 `auto_sync` 開關（預設對齊防 surprise diff 策略）；<br>③ 下游 `gated_allow_patterns` 安全白名單範式文件化（如 `^restore(?: --offline)?$`），免降級 `GATED` 即可消除 `git pull` 同步摩擦。 | `core`, `agents-workflow` | 以 **0 `pre_cli_dispatch` 開銷** 達成超越 v1 的「離線 `git pull` 後自動追平＋唯讀即時髒態感知」。 |
| **Phase 3 (P1)<br>統一健康總覽 `yscb doctor`** | ① Core 新增第 5 內建 Contributes 2.0 擴充點 `health_checks`（`BUCKET_BY_DONOR`，嚴格校驗 `SAFE` + 非互動 + 無突變 + 同模組歸屬）；<br>② 實作兩階段 `yscb doctor`（Phase 1 零 Worker 靜態體檢；Phase 2 僅探測健康模組並發聚合 + `--remote` 選配），彙整 `core` / `aw` / `vscode` / `ast` / `kdb` / `gcp` / `gdrive` 之單一就緒報告與可執行修復清單。 | `core` + 全下游模組 | 取代記憶 8~10 條 `status` 指令，提供下游開發者與 AI Agent 單一權威健康入口（亦可供 `context-init` 單步調用）。 |
| **Phase 4 (P2)<br>各模組細部 DX 打磨** | ① `ast` 區分 `[INDEX NOT BUILT]` 與過期告警、`status` 附修復指令與 `index.db` 損毀提示 `ast clean`；<br>② `kdb` `docs check` 串接 AST 失敗告警、`status` 過期指引；<br>③ `gcp` `auth status` 完整引導與無頭 `--no-browser` 說明；`gdrive` `watch on` 前置健檢與 0 opt-in 檔提示；<br>④ `aw` 單一開放計畫自動解析、`plan resume` 保留 `fix_hint`、`ANTI_TAMPER` 補齊指引欄、coding 門禁 URI 轉實體路徑、Orphan Target 修復提示；<br>⑤ Core `core` 自癒與 `.venv` 建置補進度條、控制面錯誤補 `remediation`；評估高價值模組接入 VS Code `diagnostics`/`status_bar`。 | 全下游模組 | 系統性消除日常高頻微摩擦與 Day-0 學習曲線。 |

- **後續建議（選填）**：
  1. **選項 A（建議 — 拆批落地）**：於本計畫確認調研結論後，轉為 `aw.batch`（傘計畫＋子計畫）依 **Phase 1 → Phase 2 → Phase 3 → Phase 4** 分階段走 `code.full`（或先討論鎖定本次要納入的 Phase 範圍）。
  2. **選項 B（聚焦核心痛點先做）**：僅先針對您最關注的 **Phase 1 + Phase 2**（環境錯誤可見性 + `aw`/`vscode` 離線補追與髒檢測 + `gdrive`/`gcp` 止血）直接進 `aw.discuss` 拍板細節後開 `code.full`，其餘（Phase 3 `yscb doctor` / Phase 4）轉入 `/roadmap` 或 `/todo`。
  3. **選項 C（純研究結案）**：確認結論後直接 `aw.close` 結案，並依需要登錄待辦／路線圖。

- [x] 確認開發者對調研結論與後續方向之拍板（2026-12-27：拍板採用選項 A，先詳細討論規格與下游視角規格書，再以 `aw.batch` 拆批落地）
