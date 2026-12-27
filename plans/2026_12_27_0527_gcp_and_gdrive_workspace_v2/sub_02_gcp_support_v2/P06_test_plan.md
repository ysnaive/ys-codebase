# 測試驗證計畫與實機驗收報告：`sub_02_gcp_support_v2` (Test Plan & Verification)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 測試檔案／方法名或執行指令 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 整合測試（新增） | 驗證 `config.local://gcp-support/` 跨模組讀寫 `ACCESS_DENIED`、沙盒外 `--client-secret` 引導與 `--rm-source` 匯入刪除 | FR-02, FR-04, EC-01 | `yscb/source/gcp-support/tests/test_credentials_and_oauth.py::TestCredentialsAndOAuth.test_credential_isolation_and_client_secret_import_guards` |
| **FT-02** | 整合測試（新增） | 驗證無 `refresh_token` 拒寫、刷票保留既有 `refresh_token`、缺 Scope 攔截、相同 `failed_access_token` 去重單次刷票與 `400 invalid_grant` 刪票止損 | FR-01, FR-02 | `yscb/source/gcp-support/tests/test_credentials_and_oauth.py::TestCredentialsAndOAuth.test_refresh_token_preservation_scope_union_dedup_and_invalid_grant` |
| **FT-03** | 整合測試（新增） | 驗證 Loopback 抗 `/favicon.ico` 204、靜態 CSP、常數時間 `state` 驗碼、增量 Scope 聯集與 `auth status` 零機密外洩 | FR-04, EC-01 | `yscb/source/gcp-support/tests/test_credentials_and_oauth.py::TestCredentialsAndOAuth.test_loopback_ignores_favicon_and_validates_state_and_incremental_login` |
| **FT-04 / ET-01** | 整合測試（新增） | 驗證 `download_to_vfs` 串流下載與斷線／雜湊不符 `0` `.part` 殘留、非冪等 `POST` 503 不重試、冪等 `GET`/LRO 重試與 `X-Goog-User-Project`、`chunk_bytes` 對齊、Resumable 410 `GcpResumableSessionExpiredError` 與 `auth revoke` | FR-03, EC-02 | `yscb/source/gcp-support/tests/test_transport_and_cli.py::TestTransportAndCli.{test_download_to_vfs_staging_cleanup_and_sha256_verify,test_non_idempotent_post_no_retry_and_quota_header_and_resumable_410}` |
| **RT-01** | 模組全量回歸 | 驗證 0 豁免 `dev check gcp-support --strict`、`<auto-contract>` 契約編解碼往返與全測試套件（`-W error::ResourceWarning`） | NFR-01 | `python yscb.py dev check gcp-support --strict`、`python yscb.py dev test gcp-support --all-scopes` |

---

## 2. 自動化測試實測紀錄 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01 ~ FT-04 / ET-01 / RT-01** | Passed | `dev check gcp-support --strict` → `PASS (10 files, contract=ok, 0 fails, 0 warns)`；`dev test gcp-support --all-scopes` → `9/9 PASS (7.5s, 0 ResourceWarning)` | 2026-12-27 14:07 |

---

## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)

- [x] **UX-01**：中繼子計畫依已簽核母計畫藍圖 [batch_blueprint.md](../batch_blueprint.md) §3 預先批次授權豁免逐站人工停靠，統一於 `aw.batch-review` 總驗收 `[跳過/免測]`
