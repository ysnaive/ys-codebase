### `gdrive-workspace` 組態健檢項目

- **組態與空間 opt-in**：`config://gdrive-workspace/config.project.json`、`config.local://gdrive-workspace/config.local.json`，以及於 `config://core/contribute.json` 宣告 `"gdws_sync"` 空間（未宣告時 `/gdws_sync` 預設 0 檔 Fail-Safe）。
- **核心欄位**：
  - `root_folder_id`：綁定之 Google Drive 根資料夾 ID（經 `yscb gdrive-workspace init <folder_id_or_url>` 驗證寫入；換綁須帶 `--rebind`）。
  - `repo_dir` / `default_branch`：雲端純分支容器資料夾名（預設 `"repo"`）與基底分支資料夾名（預設 `"main"`）。
  - `branch_mode`：`"auto"`（唯讀跟隨 `.git/HEAD`，無 `.git` 固定 `default_branch`）或 `"flat-main"`。
  - `exclude` / `include`：疊加於預設建置排除之雙邊軟忽略與豁免 glob（不可豁免硬安全排除如 `.env`、`*.key`）。
  - `watch_enabled`（本機層）：背景自動同步開關。
  - `git_large_file_warn_mb`：大檔誤入 Git 版控雙態非阻斷告警門檻（預設 `50` MiB，`<= 0` 停用）。
- **健檢確認**：執行 `@{task}("gdrive-workspace.status")` 確認水位已對齊且無 `large_git_file_warnings` / `conflicts`。
