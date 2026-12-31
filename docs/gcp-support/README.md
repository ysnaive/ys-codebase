---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb/source/gcp-support"
related_docs:
  - "./spec.md"
  - "../core/README.md"
last_updated: "2026-12-30"
---

# `gcp-support 2.0` 模組總覽

`gcp-support`（CLI 別名 `gcp`）是 YS-Codebase 2.0 的 Tier 0 純標準庫（`pip_dependencies: {}`）通用 Google Cloud / Workspace 認證與傳輸底座模組，專責 OAuth 2.0 User 憑證治理、增量 Scope 聚合與呼叫端無狀態串流通訊。

## 1. 分層架構拓撲（`L0 -> L4` 單向偏序）

```mermaid
flowchart TD
    M["module_entry.py (L4 GcpSupportModule)"] --> TM["token_manager.py (L3 Single-Flight Refresh & Scope Gate)"]
    M --> OA["oauth_loopback.py (L1 Single-Thread Loopback PKCE)"]
    TM --> CS["credential_store.py (L2 config.local://@/ Atomic Store)"]
    TM --> OA
    CS --> CFG["config.py + sdk.py (L0 Pure Contracts & GcpTransport)"]
    OA --> CFG
```

## 2. 五大架構不變量

1. **憑證雙向沙盒隔離**：`client_secret.json` 與 `credentials.json` 僅存於 `config.local://gcp-support/` 並採 `owner_only=True`（POSIX `0o600`）原子寫入；任何跨模組存取皆由 Core 2.0 `ScopedVfs` 攔截拋出 `ErrorCode.ACCESS_DENIED`。
2. **`refresh_token` 保命、增量 Scope 與 `invalid_grant` 止損**：授權請求為既有 `granted_scopes ∪` 全倉聚合 `oauth_scopes`，換票／刷票回傳非空 `scope` 時以 Google 實際核發集合為準（尊重細粒度權限降級）；刷票省略 `refresh_token` 時保留舊值；遇 `HTTP 400 invalid_grant` 原子移除失效 `credentials.json`（保留 `client_secret.json`）並拋 `ACCESS_DENIED`。
3. **單飛取票 + 呼叫端無狀態串流**：`GCP_ENSURE_TOKEN_REF`（`lock="gcp:auth"`）單飛管理權杖；`yscb.gcp_support.sdk.GcpTransport` 採無鎖原子快照快取權杖，於 `request_json`（含 `POST`/`PATCH`）、`upload_stream` 與 `download_to_vfs` 皆支援單次 `HTTP 401` 去重換票重試，並透過 `ScopedVfs.write_stream` 零裸 `open()` 串流下載與 `HTTPError` 即時關閉防連線洩漏。
4. **冪等安全重試與選配配額專案**：僅冪等 REST（`GET`/`HEAD`/`PUT`/`DELETE`、附 `If-Match`/`If-Generation-Match` 或 `idempotent=True`）與 Resumable 分塊 `PUT` 於 `429/5xx` 自動退避重試；一般 REST 預設 `include_quota_project=False`，`GcpPollOperationRequest` 預設 `True`。
5. **雙模輸出零機密外洩**：所有 CLI 回應 DTO 皆實作 `HumanRenderable` 與 `ExitCodeProvider`，輸出與例外訊息永不含 `access_token`、`refresh_token` 或 `client_secret` 明文。

詳盡外部契約、CLI 語法與下游接入規格見 [spec.md](./spec.md)。
