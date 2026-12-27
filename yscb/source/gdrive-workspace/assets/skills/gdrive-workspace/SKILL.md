---
name: gdrive-workspace
description: 透過 gdrive-workspace 2.0 執行 Google Drive 雙向三方同步、Model B+ 非版控大檔分流、對稱安全隔離區清理與背景監視。觸發情境：初始化雲端工作區、同步本地與 Google Drive 協作檔案、檢視衝突或大檔版控告警時。
---

# Google Drive 協作工作區操作手冊 (`gdrive-workspace`)

所有 CLI 指令遵循 /manual-yscb-cli（單行化與四級權限守門）；同步範圍採零預設顯式 Opt-in（於 `config://core/contribute.json` 宣告 `"gdws_sync"` 併入聯集空間 `/gdws_sync`）。

## 1. 日常 3 指令與低頻管理指令

| 指令 | 權限 / 鎖 | 用途 |
| :--- | :--- | :--- |
| `@{task}("gdrive-workspace.status") [--remote]` | `[SAFE]` / 無鎖 | 100% 唯讀檢視當前分支、水位、待推待拉、衝突與大檔版控告警（預設離線） |
| `@{task}("gdrive-workspace.sync_cli") [paths...] [--pull\|--push] [--prefer local\|remote] [--delete] [--dry-run] [--confirm-large]` | `[CONDITIONAL]` / `gdws:sync` | 雙向或單向三方對帳同步；衝突時以 `--prefer local\|remote` 裁決 |
| `@{task}("gdrive-workspace.watch") [on\|off]` | `[CONDITIONAL]` | 檢視或開關本機背景增量輪詢與本地監聽同步 |
| `@{task}("gdrive-workspace.init") <folder_id_or_url> [--local] [--rebind]` | `[CONDITIONAL]` / `gdws:sync` | 綁定 Google Drive 根目錄並預建 `<repo_dir>/<default_branch>/`、`.trash/` 與 `<root>/README.md`（更換既有綁定須加 `--rebind`） |
| `@{task}("gdrive-workspace.clean") [--days 30] [--dry-run]` | `[CONDITIONAL]` / `gdws:sync` | 清理（或 `--dry-run` 預覽）逾期雙向隔離區（`storage.local://gdrive-workspace/quarantine/` 與 `<root>/.trash/`）及過期續傳紀錄 |

## 2. Agent 嚴格防呆紅線

- **嚴禁自行建立雲端分支夾或繞過 `ScopedVfs` 修改 `state.db` / `.yscb_workspace_state.json`**；所有同步與分支覆蓋一律交由 `gdrive-workspace sync` 維護。
- **大量推送煞車處置**：若遇 `SECURITY_GATED` 提示預計上傳超量，必先執行 `--dry-run` 檢視或補充 `exclude`，獲開發者確認後再帶 `--confirm-large`。
- **禁止在工作區製造 `.bak` / `.conflict` / `.gdwsignore`**：衝突由 `gdrive-workspace sync [paths...] --prefer local|remote` 解決，敗方自動移入對稱隔離區；Core VFS 唯讀保護之空間（如未授權寫入的 `module.source://`）拉回時安全標記 `skipped_protected`。
