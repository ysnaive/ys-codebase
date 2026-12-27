# 連續推進綜合規格與實作紀錄：`sub_02_gcp_support_v2` (Auto-Merged Plan)

> **建立日期**：2026-12-27  
> **上游討論**：[R01_gcp_support_v2_design.md](../R01_gcp_support_v2_design.md)、[batch_blueprint.md](../batch_blueprint.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `Contributes 2.0` 增量 Scope 聚合與最小組態 | 宣告 `ExtensionPointSpec("oauth_scopes", tuple[str, ...], MergeStrategy.UNIQUE)` 與單一 `GcpSupportConfig(project_id, quota_project_id, http_timeout_sec, client_id[secret], client_secret[secret])` | R01, A-03 | P0 |
| **FR-02** | `config.local://@/` 隔離憑證治理與單飛刷票 | 憑證僅存 `config.local://@/{client_secret,credentials}.json`（`0o600` 原子寫入）；`GCP_ENSURE_TOKEN_REF`（`lock="gcp:auth"`, `SERIALIZE`）驗 Scope 差集、去重 `failed_access_token` 單飛刷票、保留舊 `refresh_token`，遇 `400 invalid_grant` 刪 `credentials.json` 並拋 `ACCESS_DENIED` | R01, A-04 | P0 |
| **FR-03** | 無狀態串流傳輸器 `GcpTransport` | `sdk.py` 公開 DTO、`GcpResumableSessionExpiredError`、3 `TaskRef` 與 `GcpTransport.{request_json, upload_stream, download_to_vfs, poll_operation}`；`download_to_vfs` 經 `ScopedVfs.write_stream` 零裸 `open()` 且 `finally` 清除 `.part`；`upload_stream` 支援 `auto/media/multipart/resumable`（`256 KiB` 校驗、404/410 拋續傳過期例外）；非冪等 `POST`/`PATCH` 預設 5xx 不重試 | R01, A-01 | P0 |
| **FR-04** | OAuth 2.0 User Loopback PKCE 與沙盒憑證匯入 | `yscb gcp auth login\|status\|revoke` 3 子命令；`login` 為 `COLD_ONLY, interactive_tty=True`，透過 `ctx.tty_*` 支援直接貼入 JSON、本機組態或工作區受管路徑 `--client-secret [--rm-source]`，單執行緒 `127.0.0.1:0` Loopback + S256 PKCE + `/favicon.ico` 204 抗噪 + `secrets.compare_digest` 驗 `state` + 純靜態 CSP HTML + `--no-browser` | R01, A-02 | P0 |
| **EC-01** | 沙盒越界、憑證隔離與零機密外洩 | 跨模組讀寫 `config.local://gcp-support/` 拋 `ACCESS_DENIED`；沙盒外 `--client-secret` 回報互動貼入指引；`auth status --json` 與日誌/錯誤零機密明文 | R01 | P0 |
| **EC-02** | 斷線暫存零殘留與過期續傳恢復 | `download_to_vfs` 斷線或 `expected_sha256` 不符時 `staging/` 0 `.part` 殘留；`resume_session_uri` 回 `404/410` 拋 `GcpResumableSessionExpiredError` | R01 | P0 |
| **NFR-01** | 零豁免憲法合規與零資源洩漏 | Tier 0 純標準庫（`pip_dependencies: {}`）；`dev check gcp-support --strict` 0 豁免通過；全測試於 `-W error::ResourceWarning` 達成 `0` 警告 | R01 | P0 |

- **既有踩坑與限制備忘**：`TaskOutcome` 無 `.unwrap()`，改檢查 `out.ok` 並呼叫 `out.error.raise_as_exception()`；`sdk.py` 禁匯入自身內部包 `gcp_support.*`（守 `SDK_PURITY_VIOLATION`）；`manifest.json` 透過 `dev manifest` 管理且不留編譯契約檔。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：嚴守 `L0 -> L4` 單向偏序：`sdk.py` + `gcp_support/config.py`（L0）← `oauth_loopback.py`（L1）← `credential_store.py`（L2）← `token_manager.py`（L3）← `module_entry.py`（L4）。
- **測試策略歸類**：新建業務／子系統 → 新建子系統測試檔：`yscb/source/gcp-support/tests/test_credentials_and_oauth.py`（憑證隔離、`refresh_token` 保留、Scope 聯集、併發刷票、`invalid_grant`、Loopback `/favicon.ico` 抗噪與三途徑匯入）、`yscb/source/gcp-support/tests/test_transport_and_cli.py`（`GcpTransport` 冪等防重試、Resumable 308/404/410、`download_to_vfs` 零殘留與雜湊核驗、`poll_operation`、CLI `status/revoke` 零外洩與 Codec 往返）。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/gcp-support/manifest.json` | Modify | 設定 `optional`（`agents-workflow`、`knowledge-db`）與 `onboarding` |
| `yscb/source/gcp-support/configurable/config.project.json.tmpl` | Modify | 預設專案組態模板（`project_id`, `quota_project_id`, `http_timeout_sec`） |
| `yscb/source/gcp-support/contributes/{gcp-support,knowledge-db,agents-workflow}.json` | New | 自身基礎 `oauth_scopes`、領域詞條與速查卡插槽注入 |
| `yscb/source/gcp-support/assets/{usage_guide,config_guide}.md` | New | 模組使用與組態速查卡 |
| `yscb/source/gcp-support/sdk.py` | New | L0 公開 DTO、`GcpResumableSessionExpiredError`、3 `TaskRef` 與無狀態 `GcpTransport` |
| `yscb/source/gcp-support/gcp_support/{__init__,config,oauth_loopback,credential_store,token_manager}.py` | New | L0~L3 組態、擴充點、Loopback PKCE、原子憑證儲存與單飛刷票管理 |
| `yscb/source/gcp-support/module_entry.py` | Modify | L4 `GcpSupportModule`（別名 `gcp`、`auth` 子群組與 3 支控制面 `@task`） |
| `yscb/source/gcp-support/README.md` | Modify | 下游用戶文檔（公開 CLI、SDK 與組態說明） |
| `yscb/source/gcp-support/tests/test_{credentials_and_oauth,transport_and_cli}.py` | New | 覆蓋 `R01` 全部 4 大驗收門檻之正負向單元與整合測試 |

- **ADR-01**：`GcpTransport` 全程採 `ScopedVfs.write_stream` 串流寫入暫存檔後 `ctx.vfs.move` 落盤，零裸 `open()`、零跨模組 VFS 越界，且天然支援實體與純記憶體 VFS。

---

## 3. 介面與例外契約規格 (P03)

```python
# yscb.gcp_support.sdk (sdk.py)
class GcpResumableSessionExpiredError(YscbError): ...
@dataclass(frozen=True, slots=True)
class EnsureTokenInput:
    required_scopes: tuple[str, ...] = ()
    failed_access_token: Optional[str] = None
    force_refresh: bool = False
@dataclass(frozen=True, slots=True)
class GcpAccessGrant:
    access_token: str; effective_quota_project_id: str; expires_at_ms: int; granted_scopes: tuple[str, ...]
@dataclass(frozen=True, slots=True)
class GcpRestRequest:
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]; url: str
    params: Mapping[str, str] = ...; headers: Mapping[str, str] = ...
    body: Optional[JsonValue] = None; if_match_etag: Optional[str] = None
    include_quota_project: bool = False; idempotent: Optional[bool] = None
    required_scopes: tuple[str, ...] = (); timeout_sec: Optional[float] = None
@dataclass(frozen=True, slots=True)
class GcpRestResponse:
    status_code: int; headers: Mapping[str, str]; body: JsonValue; etag: Optional[str] = None
@dataclass(frozen=True, slots=True)
class GcpPollOperationRequest:
    operation_url: str; include_quota_project: bool = True; required_scopes: tuple[str, ...] = ()
    poll_interval_sec: float = 2.0; max_poll_interval_sec: float = 15.0; timeout_sec: float = 1800.0
@dataclass(frozen=True, slots=True)
class GcpOperationResult:
    name: str; metadata: Optional[JsonObject]; response: Optional[JsonObject]
GCP_ENSURE_TOKEN_REF: TaskRef[EnsureTokenInput, GcpAccessGrant]
GCP_REST_CALL_REF: TaskRef[GcpRestRequest, GcpRestResponse]
GCP_POLL_OPERATION_REF: TaskRef[GcpPollOperationRequest, GcpOperationResult]
class GcpTransport:
    def request_json(self, ctx: TaskContext, req: GcpRestRequest) -> GcpRestResponse: ...
    def upload_stream(self, ctx: TaskContext, *, method: Literal["POST", "PUT", "PATCH"], url: str, src_uri: SemanticUri | str, ...) -> GcpRestResponse: ...
    def download_to_vfs(self, ctx: TaskContext, *, url: str, dst_uri: SemanticUri | str, ...) -> str: ...
    def poll_operation(self, ctx: TaskContext, req: GcpPollOperationRequest) -> GcpOperationResult: ...
```

- **錯誤與例外契約**：未登入／缺 Scope／`invalid_grant` 拋 `ACCESS_DENIED`；續傳 404/410 拋 `GcpResumableSessionExpiredError(TRANSPORT_LOST)`；下載雜湊不符拋 `STORAGE_CORRUPT`；Loopback / LRO 逾時拋 `TASK_TIMEOUT`。
- **Bottom-Up 實作順序**：`manifest` / `contributes` / `assets` → `sdk.py` → `gcp_support/{config,oauth_loopback,credential_store,token_manager}.py` → `module_entry.py` → `tests/` → `README.md` + `docs/gcp-support/`。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：併發多個下游請求同時收到 `401` 時如何避免重複打 `/token` 造成 token 風暴？解法：`GCP_ENSURE_TOKEN_REF` 持 `lock="gcp:auth"` (`SERIALIZE`)，收到 `failed_access_token` 時若磁碟最新憑證的 `access_token != failed_access_token` 且仍有效，直接回傳新票免重刷。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/gcp-support/{README,spec,design,reference}.md` | New | 模組總覽、下游規格、架構不變量與 SDK/CLI 速查 |
| **微觀 (Docstrings)** | `yscb/source/gcp-support/{sdk,module_entry,gcp_support/*}.py`, `README.md` | New/Modify | 公開契約 Docstrings 與用戶手冊 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：配置 `manifest.json`、`configurable/`、`contributes/`、`assets/`
- [x] **TASK-02**：實作 `sdk.py`（公開 DTO、`GcpResumableSessionExpiredError`、3 `TaskRef` 與無狀態 `GcpTransport`）
- [x] **TASK-03**：實作 `gcp_support/{__init__,config,oauth_loopback,credential_store,token_manager}.py` 與 `module_entry.py`
- [x] **TASK-04**：撰寫 `tests/test_{credentials_and_oauth,transport_and_cli}.py` 並通過 `dev check gcp-support --strict` 與 `dev test gcp-support --all-scopes`
- [x] **TASK-DOC**：更新 `yscb/source/gcp-support/README.md` 與 `docs/gcp-support/{README,spec}.md`

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | 移除無實質作用之空 `contributes/gcp-support.json`（`{"oauth_scopes": []}`），因 `dev/checker.py:_schema_content_sig` 檢查未安裝模組自貢獻之凍結 `MappingProxyType` 會拋 `TypeError`；已登記母計畫 `deferred_issues.md` `DI-01`（Non-Blocking），不影響下游模組貢獻 | 已登記 `DI-01` 並通過 `dev check gcp-support --strict` |
