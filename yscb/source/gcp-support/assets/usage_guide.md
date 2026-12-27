### GCP 認證與通用雲端傳輸底座 (`gcp-support`, 別名 `gcp`)

- **定位**：提供 OAuth 2.0 User 沙盒隔離憑證治理（`config.local://gcp-support/`）、增量 Scope 聚合（`contributes/gcp-support.json`）與呼叫端無狀態串流傳輸器 `yscb.gcp_support.sdk.GcpTransport`。
- **常用指令**：
  - `@{task}("gcp-support.auth.login")`：於人類互動終端登入並授權（支援直接貼入 Desktop OAuth JSON、`--client-secret <workspace_path> [--rm-source]` 或 `--no-browser`）。
  - `@{task}("gcp-support.auth.status")`：檢視憑證就緒度、已授權／缺漏 Scope 與有效配額專案（支援 `--json`，零機密明文）。
  - `@{task}("gcp-support.auth.revoke")`：撤銷雲端權杖並移除本機 `credentials.json`（保留 `client_secret.json`）。
