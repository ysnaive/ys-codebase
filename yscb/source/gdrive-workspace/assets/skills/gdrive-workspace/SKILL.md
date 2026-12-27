---
name: gdrive-workspace
description: 透過 gdrive-workspace 2.0（別名 gdws）執行 Google Drive 雙向三方同步、Model B+ 非版控大檔分流、對稱安全隔離區清理與背景監視。觸發情境：初始化雲端工作區、同步本地與 Google Drive 協作檔案、檢視衝突或大檔版控告警時。
---

# Google Drive 協作工作區操作手冊 (`gdrive-workspace`)

所有 CLI 指令遵循 /manual-yscb-cli（單行化與四級權限守門）。

## 1. 日常 3 指令與低頻管理指令

| 指令 | 權限 / 鎖 | 用途 |
| :--- | :--- | :--- |
| `@{task}("gdrive-workspace.status") [--remote]` | `[SAFE]` / 無鎖 | 100% 唯讀檢視當前分支、水位、待推待拉、衝突與大檔版控告警（預設離線） |
| `@{task}("gdrive-workspace.sync") [paths...] [--pull\|--push] [--prefer local\|remote] [--delete] [--dry-run] [--confirm-large]` | `[CONDITIONAL]` / `gdws:sync` | 雙向或單向三方對帳同步；衝突時以 `--prefer local\|remote` 裁決 |
| `@{task}("gdrive-workspace.watch") [on\|off]` | `[CONDITIONAL]` | 檢視或開關本機背景增量輪詢與本地監聽同步 |
| `@{task}("gdrive-workspace.init") <folder_id_or_url> [--local] [--rebind]` | `[CONDITIONAL]` / `gdws:sync` | 綁定 Google Drive 根目錄（更換既有綁定須顯式加 `--rebind`） |
| `@{task}("gdrive-workspace.clean") [--days 30] [--delete]` | `[CONDITIONAL]` / `gdws:sync` | 清理逾期雙向隔離區（`quarantine/` 與 `_quarantine/`）及過期續傳紀錄 |

## 2. Agent 嚴格防呆紅線

- **嚴禁自行建立雲端分支夾或繞過 `ScopedVfs` 修改 `state.db` / `_workspace_state.json`**；所有同步與分支覆蓋一律交由 `gdws sync` 維護。
- **大量推送煞車處置**：若遇 `SECURITY_GATED` 提示預計上傳超量，必先執行 `--dry-run` 檢視或補充 `exclude`，獲開發者確認後再帶 `--confirm-large`。
- **禁止在 `project://` 製造 `.bak` / `.conflict` / `.gdwsignore`**：衝突由 `gdws sync [paths...] --prefer local|remote` 解決，敗方自動移入對稱隔離區。
