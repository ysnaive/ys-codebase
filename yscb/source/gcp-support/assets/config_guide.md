### `gcp-support` 組態健檢項目

- **組態檔**：`config://gcp-support/config.project.json`（專案共用）與 `config.local://gcp-support/config.local.json`（本機私密）。
- **核心欄位**：
  - `project_id` / `quota_project_id`：預設 GCP Project ID 與計費／配額專案（Workspace API 預設不帶 `X-Goog-User-Project`）。
  - `http_timeout_sec`：單次 HTTP 連線／讀寫逾時秒數（預設 `30.0`，範圍 `1.0 ~ 600.0`）。
  - `client_id` / `client_secret`（`secret_field`，僅存本機層）：選配替代 `config.local://gcp-support/client_secret.json`，設定指令：`yscb config set gcp-support client_id <id> --local`。
- **健檢確認**：執行 `@{task}("gcp-support.auth.status")` 確認無缺漏 `oauth_scopes` 且憑證就緒。
