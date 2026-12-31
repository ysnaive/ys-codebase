---
doc_type: "coding.spec"
status: "active"
source_paths:
  - "yscb/source/gcp-support/sdk.py"
  - "yscb/source/gcp-support/module_entry.py"
  - "yscb/source/gcp-support/gcp_support"
related_docs:
  - "./README.md"
  - "../core/reference.md"
last_updated: "2026-12-30"
---

# `gcp-support 2.0` 下游介面與行為規格

本文件定義 `module:gcp-support` 面向外部使用者與下游業務模組之組態、擴充點、CLI 與公開 SDK 契約。

## 1. `Contributes 2.0` 擴充點與組態

- **擴充點 `oauth_scopes`**（`MergeStrategy.UNIQUE`）：下游模組於 `contributes/gcp-support.json` 宣告 `{"oauth_scopes": ["https://www.googleapis.com/auth/..."]}`，由 Core 2.0 自動去重聚合。
- **組態契約 `GcpSupportConfig`**：

| 欄位 | 型別 | 預設值 | 層級 | 說明 |
| :--- | :--- | :--- | :--- | :--- |
| `project_id` | `str` | `""` | `config.project.json` | 預設 GCP Project ID |
| `quota_project_id` | `str` | `""` | `config.project.json` | 計費／配額專案（空字串回退 `project_id`） |
| `http_timeout_sec` | `float` | `30.0` | `config.project.json` | 單次 HTTP 請求與分塊逾時秒數（有限值，`1.0 ~ 600.0`） |
| `client_id` | `str` (`secret_field`) | `""` | `config.local.json` | 選配本機 OAuth Client ID |
| `client_secret` | `str` (`secret_field`) | `""` | `config.local.json` | 選配本機 OAuth Client Secret |

## 2. CLI 子命令（別名 `gcp`）

| 指令 | `TaskId` | 派發 / 鎖 | 行為摘要 |
| :--- | :--- | :--- | :--- |
| `yscb gcp auth login [--client-secret <path>] [--rm-source] [--no-browser]` | `gcp-support.auth.login` | `COLD_ONLY` / `interactive_tty=True` / `gcp:auth` | 支援互動貼入 JSON、本機組態或工作區路徑匯入；單執行緒 `127.0.0.1` S256 PKCE Loopback（含請求 socket 逾時防護）或 `--no-browser`（隨機 CSRF `state` 與 `error=` 驗證） |
| `yscb gcp auth status [--json]` | `gcp-support.auth.status` | `HYBRID` / 無鎖唯讀 | 依 `(client_configured, credentials_present, missing_scopes, token_valid)` 分級輸出操作指引與自動刷新說明（零機密明文） |
| `yscb gcp auth revoke [--json]` | `gcp-support.auth.revoke` | `HYBRID` / `gcp:auth` | 最佳努力撤銷雲端權杖並移除本地 `credentials.json`（保留 `client_secret.json`） |
| *(內部探針：`core` `health_checks`)* | `gcp-support.health_check` | `HYBRID` / 純本地零網路 | 核驗 `client_secret`、`credentials.json` 與貢獻 `oauth_scopes` 覆蓋率，供 `yscb doctor` 彙總 |

## 3. 公開 SDK 契約（`yscb.gcp_support.sdk`）

- **公開 `TaskRef`**：`GCP_ENSURE_TOKEN_REF`（`EnsureTokenInput -> GcpAccessGrant`）、`GCP_REST_CALL_REF`（`GcpRestRequest -> GcpRestResponse`）、`GCP_POLL_OPERATION_REF`（`GcpPollOperationRequest -> GcpOperationResult`）。
- **公開例外**：`GcpResumableSessionExpiredError`（繼承 `YscbError(ErrorCode.TRANSPORT_LOST)`，於 `resume_session_uri` 回 HTTP `404`/`410` 時拋出）。
- **無狀態傳輸器 `GcpTransport`**：
  - `request_json(ctx, req)`：自動取票（無鎖原子快照快取）、所有 HTTP 方法（含 `POST`/`PATCH`）皆支援單次 `401` 去重換票重試、冪等請求 `429/5xx` 退避重試，並對凍結 `MappingProxyType` 載荷自動遞迴解凍為標準 JSON 序列化。
  - `upload_stream(ctx, ...)`：支援 `auto` / `media` / `multipart` / `resumable`（強制 `chunk_bytes` 為 `256 KiB` 正整數倍；全路徑支援單次 `401` 換票重試；`resumable` 支援 `308` 進度續傳、分塊 `PUT` `429/5xx` 有界退避重試、網路／短讀截斷／無效 `308` 快速失敗為 `TRANSPORT_LOST`，`404/410` 拋 `GcpResumableSessionExpiredError`）。
  - `download_to_vfs(ctx, ...)`：支援單次 `401` 換票重試，經 `ScopedVfs.write_stream` 寫入呼叫端 `storage.local://@/staging/*.part`，核驗 `expected_sha256`（不符拋 `STORAGE_CORRUPT`）後原子 `move`，`finally` 保證 `0` 殘留。
  - `poll_operation(ctx, req)`：輪詢 AIP-151 Operation URL 至 `done=True`（預設 `include_quota_project=True`）。
