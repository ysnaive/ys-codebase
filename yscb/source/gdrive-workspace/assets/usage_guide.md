### Google Drive 協作工作區 (`gdrive-workspace`, 別名 `gdws`)

- **定位**：低心智負擔雙向雲端協作、異地備份與 Model B+ 免雙寫 `.gitignore` 大檔分流同步模組（工作區零 `.bak`/`.trash`/Shortcut）。
- **日常 3 指令**：
  - `@{task}("gdrive-workspace.sync")`：`yscb gdws sync [paths...] [--pull|--push] [--prefer local|remote] [--delete] [--dry-run] [--confirm-large]`
  - `@{task}("gdrive-workspace.status")`：`yscb gdws status [--remote]`（無鎖唯讀，預設 100% 離線）
  - `@{task}("gdrive-workspace.watch")`：`yscb gdws watch [on|off]`（切換本機背景增量監視）
- **低頻管理指令**：`@{task}("gdrive-workspace.init")`（綁定／`--rebind` 雲端根資料夾）、`@{task}("gdrive-workspace.clean")`（清理逾期雙向隔離區與過期續傳紀錄）。
