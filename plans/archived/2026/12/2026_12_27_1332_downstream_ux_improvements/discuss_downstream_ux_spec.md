# 目標對齊與決策討論 (Discussion & Decisions)

> **建立日期**：2026-12-27  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與問題定義 (Context & Problem Statement)

- **原始需求與核心目標**：基於 [R01_downstream_ux.md](./R01_downstream_ux.md) 對 `legacy/1.x`（v1）與 `core_v2`（v2）之全倉實證盤點，系統性修補 YSCB 2.0 在下游消費專案中的四大 UX 斷鏈：① Day-0 進場與指令前懶驗證自癒；② 離線漂移補追與 `agents-workflow`／`vscode-support` 事件重釋出閉環；③ Core 統一 `health_checks` 擴充點與 `yscb doctor` 健康總覽；④ 各下游模組細部防呆與可觀測性打磨。最終所有行為契約以本目錄之純下游視角規格書 [downstream_ux_spec.md](./downstream_ux_spec.md) 為唯一驗收基準（SSOT），後續採 `aw.batch` 拆分子計畫分批落地。
- **既有資產復用與查重 (Reuse Discovery)**：
  - 復用 Core 2.0 既有 `gated_allow_rules` 機制（`entrypoint.py:515-565` 原生涵蓋 `core`）放行標準 `restore`，零新增重複安全引擎。
  - 復用 `yscb.py` 既定啟動前鉤子位置（鄰近 `_ensure_deterministic_core_present`）疊加 3-stat 印記快路徑與委派 `core restore`，不重複實作套件求解與 `.venv` 建置。
  - 復用 `agents-workflow` 既有 `_try_short_circuit_release`（`releaser.py:356-460`）抽離純唯讀 `check_release_freshness`。
  - 復用 Core 既有 `config_watch_roots` 對 `config.local/` 的監聽與 `CONFIG_CHANGED_EVENT`，零修改 `core` 即讓線上 Daemon 之 `gdrive-workspace` 感知冷行程 `gcp auth login` 寫入憑證。
  - 復用 `dev` 既有 `CompileContractsOutput.tasks_index` 檢驗 `manifest.json:onboarding`，零額外編譯與零磁碟契約殘留。
- **明確排除邊界 (Explicitly Excluded)**：
  1. **VS Code 跨模組視覺接入**（不為 `ast`/`kdb`/`gcp`/`gdrive` 新增 `contributes/vscode-support.json` 視圖、狀態列或 Problems 面板）。
  2. **阻塞式 `pre_cli_dispatch` Veto 鉤子**（不仿 v1 掛載全域指令前重釋出）。
  3. **獨立 Lockfile（`yscb.lock`）**、**`ast` 調高 `auto_sync_max_dirty_files` 或空庫自動全量建庫**、**跨大版本自動升級**、**恢復 `gdrive-workspace` `gdws` 別名**。
- **影響範圍與依賴邊界**：涵蓋 `yscb.py`、`yscb/source/{core,dev,agents-workflow,agents-workflow-coding,vscode-support,ast,knowledge-db,gcp-support,gdrive-workspace}/`、各模組下游隨包文檔（`README.md` / `assets/*_guide.md`）、根 `README.md` 與母倉 `docs/` 技術規格。

---

## 2. 決策紀錄與確認清單 (Decision Records)

- **DR-01（下游視角規格書與雙層文檔定位）**：於本計畫目錄建立純下游視角規格書 [downstream_ux_spec.md](./downstream_ux_spec.md) 作為全體子計畫之唯一驗收基準（SSOT）；各子計畫落地時同步更新對應下游隨包文檔與母倉 `docs/` 規格，維持內外視角隔離。
- **DR-02（批次納入範疇與排除邊界）**：`R01` 所列 **Phase 1 ~ Phase 4 全數納入**本次 `aw.batch` 計畫；**VS Code 跨模組視覺接入**嚴格列為 `Out-of-Scope`。
- **DR-03（`agents-workflow` 自動重釋出 `auto_sync` 預設策略）**：`AwConfig` 新增 `auto_sync: bool = True`（預設開啟），行為完全對齊 `vscode-support`——無論是否首次發布（不以 `release_manifest.json` 存在為門檻），收到 `CONFIG_CHANGED_EVENT` 或 `WORKSPACE_RELOADED_EVENT` 時皆自動執行短迴路檢查與重釋出；事件處理器必檢 `ReleaseReport.ok` 並持久化失敗診斷，杜絕靜默吞錯。
- **DR-04（`yscb restore` 專案級常規化授權模型）**：因 `yscb.config.json` 屬專案級版控宣告，將本機運行態對齊之常規 `restore` 屬日常操作；由 `core` 於自身 `contributes/core.json` 內建 `gated_allow_rules` 條目 `core.restore_default`（正則 `^restore(?: --offline)?$`），使標準 `restore` / `restore --offline` 開箱降級視同 `[CONDITIONAL]` 免審批直通，同時保留 `--ignore-sha256`、`--provider`、`--force`、跨工作區呼叫與 Fail-Closed 損毀場景為 `[GATED]`。
- **DR-05（指令前懶驗證印記閘門與自動還原）**：採 `yscb.py` 印記檔 `yscb/.cache/core/env_verify_stamp.json` 雙觸發機制——① 快路徑 3 次本地 `os.stat`（`yscb.config.json` `(mtime_ns, size)`、`.modules/` `mtime_ns`、`py_tag`）於 `env_verify_interval_sec = 21600`（6 小時）內零開銷放行；② 檔案異動／換機／換 Python **即時觸發**，滿 6 小時觸發週期本地深度核驗；③ 偵測缺漏或版本／`.venv` 漂移且非豁免指令（管理／說明／診斷指令）時，若 `auto_restore_on_drift = True` 則向 `stderr` 印進度並委派 `core restore` 自癒後接續執行原指令（嚴守 Fail-Closed 與 `--json` `stdout` 純淨）。
- **DR-06（Daemon 開機離線漂移補追）**：Core Daemon 於 `.cache/daemon/offline_sync_fp.json` 持久化 `config` 層與 `.modules/` 合併雜湊；開機進入 `startup_catchup` 時僅於無快取檔（首次開機）或偵測到真實離線漂移時發射 `CONFIG_CHANGED_EVENT`，維持 Core 零領域偏見並讓 `aw` / `vscode-support` 自動追平離線異動。
- **DR-07（Core `health_checks` 擴充點與兩階段 `yscb doctor`）**：Core 新增第 5 內建擴充點 `health_checks`（`BUCKET_BY_DONOR`，純 Domain 1 契約，強制校驗同模組 `SAFE` + 非互動 + 無突變），全體下游模組（`aw`、`vscode`、`ast`、`kdb`、`gcp`、`gdrive` 與選配 `dev`）皆註冊自身探針；提供兩階段 `python yscb.py doctor`（預設純本地零網路，支援 `--json` / `--remote` / `--strict`；退出碼：預設僅 `error` 回 `1`，`--strict` 任一非 `ok` 回 `1`），並對接更新 `context-init` 技能。
- **DR-08（全模組微內核零領域偏見鐵律）**：微內核零領域偏見為**全模組共同嚴格遵守條目**（不僅止 `core` 內核）；所有模組均嚴禁硬編碼非直接相依／選配模組名稱或領域邏輯，跨模組協作（含 `health_checks`、`context-init`、事件聯動與文件引導）一律透過 Contributes 2.0 擴充點、顯式宣告相依或標準系統事件完成。
- **開放議題與待確認項**：無（已獲開發者拍板並核准轉入 `aw.batch` 藍圖規劃）。

- [x] 確認核心目標、驗收準則與排除邊界皆已與開發者對齊（2026-12-27 開發者拍板並補充 DR-08，指示轉入 `/workflow-batch /auto`）
