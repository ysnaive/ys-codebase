---
doc_type: "coding.spec"
status: "active"
source_paths:
  - "yscb/source/gdrive-workspace/sdk.py"
  - "yscb/source/gdrive-workspace/module_entry.py"
  - "yscb/source/gdrive-workspace/gdrive_workspace"
related_docs:
  - "./README.md"
  - "../gcp-support/spec.md"
last_updated: "2026-12-30"
---

# `gdrive-workspace 2.0` 下游介面與行為規格

本文件定義 `module:gdrive-workspace` 之組態契約、`/gdws_sync` 顯式 Opt-in 空間、5 支 CLI 子命令、五階對帳矩陣、背景監視與公開 SDK。

## 1. 組態契約 `GdriveWorkspaceConfig` 與 `/gdws_sync` 空間

- **零預設同步空間**：`gdrive-workspace` 註冊零入口聯集錨點 `gdrive-workspace/gdws_sync`（合成 `/gdws_sync`），預設不同步任何檔案；專案或下游模組須於 `config://core/contribute.json`（或模組 `contributes/core.json`）顯式宣告 `"gdws_sync"` 並指定 `entries` / `exclude` / `compose`。

| 組態欄位 | 型別 | 預設值 | 層級 | 用途 |
| :--- | :--- | :--- | :--- | :--- |
| `root_folder_id` | `str` | `""` | `config.project.json`（`--local` 寫本機層） | 綁定之 Google Drive 根資料夾 ID |
| `repo_dir` | `str` | `"repo"` | `config.project.json` | 雲端純分支容器資料夾名稱（不可為保留名或含路徑分隔符） |
| `default_branch` | `str` | `"main"` | `config.project.json` | 基底分支名稱（對應 `<repo_dir>/<default_branch_dir>/`） |
| `branch_mode` | `Literal["auto", "flat-main"]` | `"auto"` | `config.project.json` | 唯讀跟隨 `.git/HEAD` 或強制映射至基底分支 |
| `exclude` / `include` | `tuple[str, ...]` | `()` | `config.project.json` | 雙邊軟忽略與豁免 glob（不可豁免硬安全規則） |
| `watch_enabled` | `bool` | `False` | `config.local.json` | 本機背景自動同步開關 |
| `git_large_file_warn_mb` | `int` | `50` | `config.project.json` | 大檔未受 `.gitignore` 保護之雙態非阻斷告警門檻（`<= 0` 停用） |

## 2. CLI 5 子命令（均為 `HYBRID` / `interactive_tty=False`）

| CLI 指令 | `TaskId` | 安全分級 / 鎖 | 行為摘要 |
| :--- | :--- | :--- | :--- |
| `yscb gdrive-workspace sync [paths...] [--pull\|--push] [--prefer local\|remote] [--delete] [--dry-run] [--confirm-large]` | `gdrive-workspace.sync_cli` | `CONDITIONAL` / `gdws:sync` | 五階純雜湊對帳（支援單路徑遠端樹剪枝與 `ProgressEvent` 回報）；`>500` 檔或 `>500 MiB` 未帶 `--confirm-large` 拋 `SECURITY_GATED`；僅全量無衝突雙向同步推進 `changes_page_token` 與執行死分支／墓碑 GC |
| `yscb gdrive-workspace status [--remote]` | `gdrive-workspace.status` | `SAFE` / 無鎖 MVCC | 100% 唯讀 `read_snapshot()`（零 DB 寫入、預設離線標註 `pending_pull=offline`，揭露 `watch_paused_reason`、0 opt-in 提示與衝突修復建議） |
| `yscb gdrive-workspace watch [on\|off\|toggle]` | `gdrive-workspace.watch` | `CONDITIONAL` | 檢視或切換 `config.local.json` 之 `watch_enabled`（`watch on` 前置健檢綁定、憑證與 Daemon 在線狀態；因認證／`403` 暫停時記錄當下憑證就緒態與到期時間防止重複暫停／恢復迴圈，僅於重新登入或刷新權杖後透過 `CONFIG_CHANGED_EVENT` 與輪詢自動恢復，並經結構化 `ctx.logger` 記帳） |
| *(內部探針：`core` `health_checks`)* | `gdrive-workspace.health_check` | `SAFE` / 純本地（支援 `--remote`） | 核驗 `root_folder_id`、`/gdws_sync` 檔案數、`watch_paused_reason` 與本機衝突數，供 `yscb doctor` 彙總 |
| `yscb gdrive-workspace init <folder_id_or_url> [--local] [--rebind]` | `gdrive-workspace.init` | `CONDITIONAL` / `gdws:sync` | 先檢本機 `--rebind` 柵欄再驗證根夾與 `driveId`，預建 `<repo_dir>/<default_branch>/`、`<root>/.trash/` 與統一 `<root>/README.md`；先持久化設定檔（`CORE_CONFIG_SET_REF`）再提交 `state.db` 重綁水位，避免設定寫入失敗造成基準清空與鎖定分裂 |
| `yscb gdrive-workspace clean [--days 30] [--dry-run]` | `gdrive-workspace.clean` | `CONDITIONAL` / `gdws:sync` | 檢核負數 `days`（拒絕並拋 `CONFIG_INVALID`）與重綁柵欄後清理（或 `--dry-run` 零副作用預覽）逾期本地／雲端 `.trash/` 隔離批次與超過 7 天之過期 `upload_sessions` |

## 3. 公開 SDK 與五階對帳語意（`yscb.gdrive_workspace.sdk`）

- **公開 `TaskRef`**：
  - `GDWS_SYNC_REF`（`gdrive-workspace.sync`，`SyncInput -> SyncOutput`，`cli=None` 專責型別化跨模組呼叫，與 `sync_cli` 共用 `gdws:sync` 鎖；`exit_code=1` 當且僅當 `conflicts` 非空）
  - `GDWS_STATUS_REF`（`gdrive-workspace.status`，`StatusInput -> StatusOutput`，`exit_code=0`）
  - `GDWS_CLEAN_REF`（`gdrive-workspace.clean`，`CleanInput(days, dry_run) -> CleanOutput`）
- **五階三方規則**：① `L == R`（對齊基準並安全蒸發等於基底分支之冗餘 overlay）→ ② `M != None and seen_seq < M.q and L == M.s and R != L`（多本地端 `git pull` 安全快轉；`.gitignore` 大檔快轉前自動備份至本地隔離區）→ ③ `B == R and L != B`（僅本地異動）→ ④ `B == L and R != B`（僅遠端異動）→ ⑤ 其餘（真衝突，未傳 `--prefer` 跳過報 `CONTENT_CONFLICT`；重複夾與同名檔夾碰撞標記 `REMOTE_DUPLICATE` 並阻斷子孫）。
- **單向隔離與背景監視**：`--pull` 跳過 Step 0 補刷且絕不改動遠端或刪除待刷標記；`--push` 絕不改動本地；背景 `@on_event(SPACE_UPDATED_EVENT)` 與 `@periodic(60s)` 皆掛載 `DAEMON_ONLY`＋`lock="gdws:sync"`，其中 `AncestryNoiseFilter` 維護存活於 `invalidate_all()` 之 `known_managed_folders` 確保託管夾移出或刪除必觸發重掃；`poll_drive_changes` 嚴格區分真實 HTTP `410`／失效 `pageToken`（`BUSINESS_FAILURE` 重置快取並觸發重掃）與瞬斷 `TRANSPORT_LOST`（原樣拋出不清空快取）。

## 4. 選配 VS Code 整合契約 (`contributes/vscode-support.json`)

- **無頭零硬依賴與零副作用讀取**：`manifest.json` 僅宣告 `"optional"` 依賴 `vscode-support >= 2.0.0.0`（私有 `gdrive_workspace/vscode_dtos.py` 於未裝時回退等價冷凍 dataclass）；全部 provider（`gdrive-workspace.vscode_view`、`gdrive-workspace.vscode_status_bar`、`gdrive-workspace.vscode_diagnostics`）皆為無鎖 `SAFE` 純本地唯讀，無 `state.db` 時絕不建庫且零網路呼叫。
- **`Google Drive Workspace` 定高儀表板**：採 `render_mode="dashboard"`，頂欄呈現當前分支與 `WATCH ON/OFF/PAUSED/UNBOUND` 狀態徽章、次行顯示 `Root ... · MM-DD HH:MM UTC`，內含 2×2 KPI（`Pending Push`、`Opted-in`、`Quarantine`、`Large >=50M` — **大檔僅計數統計，零 Warning 節點與零 Problems 警告**）及單行 `Conflicts` 條；標題列提供 `Sync (Dry-Run)`、`Sync`、`Toggle Watch` 與終端型 `Check Remote`（`run_in_terminal=true`）。
- **條件狀態列、純衝突診斷與離線快照**：健康無衝突無暫停時狀態列回傳 `visible=False` 隱藏；Problems 面板僅投射真實檔案衝突（`severity="error"`），部分路徑同步完成時會依精確路徑與目錄前綴（`<target>/...`）清除已解決之舊衝突；同步與視圖刷新寫入 `cache://gdrive-workspace/{last_sync_summary,vscode_view,vscode_status_bar}.json` 供休眠零喚醒顯示（寫入異常經結構化 `ctx.logger.warning` 記錄而不阻斷同步）。
