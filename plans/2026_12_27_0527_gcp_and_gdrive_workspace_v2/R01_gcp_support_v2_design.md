# 專題調研與分析報告：`gcp-support 2.0` 架構設計規格與母倉契約審批

> **調研主題**：`gcp-support 2.0`（Google OAuth 2.0 User 隔離憑證單飛治理、增量 Scope 聚合與零拷貝無狀態雲端傳輸底座）  
> **建立日期**：2026-12-27  
> **狀態帳本**：[plan.md](./plan.md)  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心命題**：將 1.x `gdrive-support` 中緊耦合的 Google OAuth 認證流程與 HTTP 重試傳輸層抽離為正交 Tier 0 通用底座模組 `module:gcp-support`（CLI 別名 `gcp`），以統一原語支撐 `gdrive-workspace` 及未來 Google Cloud / Workspace 下游模組（批次翻譯、遠端容器、Google Forms）。
- **調研範疇與約束條件**：
  - 完整收錄並固化新版架構設計規格（`Final Converged Architecture Spec`，8-Round Blind Pro/Con Certified）。
  - 對照 YS-Codebase 2.0 母倉真實源碼（`yscb/source/core/` 與 `yscb/source/dev/`）逐條靜態核驗 SDK 匯出、VFS 隔離、TTY 互動、`Module.config_type`、`dev check` 規則與 CLI 契約，標定進入實作前必解之對齊決策。

---

## 2. 核心分析與實證評估 (Core Analysis & Evaluation)

### 2.1 新版架構設計規格原稿：`gcp-support 2.0`

> **所屬層級**：`Tier 0 雲端認證與通用 GCP / Workspace 傳輸基礎模組`（`module:gcp-support`，CLI 短別名 `gcp`）
> **模組路徑**：`yscb/source/gcp-support/`（原稿標註 `core_v2/yscb/source/gcp-support/`，已依 2.0 晉升現況記於審批對齊項；公開契約 `yscb.gcp_support.sdk` 對應 `sdk.py`，入口 `module_entry.py`）
> **依賴上限（Allowed Imports）**：`core.surface.sdk`、`core.surface.sdk.advanced` 與 Python 3.11+ 標準庫（`urllib.request`、`urllib.parse`、`urllib.error`、`http.server`、`ssl`、`hashlib`、`secrets`、`base64`、`json`、`time`、`uuid`、`getpass`、`webbrowser`、`types`、`pathlib`［嚴格僅限 `PurePosixPath` 與 `PurePath`］）
> **第三方執行期依賴（`pip_dependencies`）**：無（`{}`，100% 純標準庫 Tier 0 同進程載入）
> **靜態憲法合規（`dev check 2.0`）**：零豁免通過全部規則（零 `pathlib.Path` / `PosixPath` / `WindowsPath`、零 `os.path`、零 `os.rename`、零 `subprocess`、零 `threading.Lock` / `Thread`、零 `@lru_cache`）
> **狀態**：`Final Converged Architecture Spec（8-Round Blind Pro/Con Certified — 0 P0 / 0 P1）`

#### 2.1.1 模組定位、1.x 解耦演進與五大架構不變量

- **模組定位與 Phase 1 職責邊界**：
  - **Phase 1 聚焦單一認證模型（OAuth 2.0 User）**：僅實作桌面／CLI 使用者授權（Loopback IP `http://127.0.0.1:<ephemeral_port>/callback` + S256 PKCE + `state` 防偽，以及無瀏覽器環境 `--no-browser` 授權碼回貼），不預先塞入 Service Account、Workload Identity Federation 或 ADC 複雜分支；內部 `AuthGrantProvider` 介面保留未來橫向擴充接縫。
  - **一次對準四大下游場景且零特定產品耦合**：`gcp-support` 內部嚴禁出現任何 `drive/v3`、`parents`、`trashed` 等單一 API 專屬字串，以統一原語無縫支撐：
    1. **`gdrive-workspace`（`gdws`）**：Google Drive API v3 檔案樹對帳、狀態檔讀寫核驗與 GB 級大檔 Resumable 續傳。
    2. **批次文檔翻譯（未來模組）**：Cloud Translation API v3 `batchTranslateDocument` 搭配 Google Cloud Storage（GCS）暫存桶上下傳與 LRO 輪詢。
    3. **遠端運行容器（未來模組）**：Cloud Run Jobs API v2 `jobs.run` / Cloud Batch 作業觸發、Execution LRO 狀態追蹤與日誌讀取。
    4. **Google Forms 自動化（未來模組）**：Google Forms API 建立表單、`batchUpdate` 與讀取問卷回覆。
- **五大架構不變量**：
  1. **憑證雙向沙盒隔離不變量（`config.local://gcp-support/`）**：OAuth 用戶端設定 `client_secret.json` 與授權權杖 `credentials.json` 僅能存放於 `config.local://gcp-support/`（由 Core 2.0 `_MODULE_READ_ISOLATED_SCHEMES` 強制保護，任何其他業務模組連唯讀存取皆會遭 `ScopedVfs` 攔截拋出 `ErrorCode.ACCESS_DENIED`），並以 `0o600` 權限原子寫入。
  2. **`refresh_token` 合併保留、增量 Scope 聯集與 `400 invalid_grant` 優雅止損不變量**：授權 URL 強制帶入 `access_type=offline`、`include_granted_scopes=true` 與 `prompt=consent`，且請求之 `scope` 恆取「既有 `credentials.json` 已授權 `granted_scopes` ∪ 當前全倉聚合 `oauth_scopes`」聯集（絕不因重登而縮減既有權限）。寫入 `credentials.json` 時若 Token Endpoint 回應省略 `refresh_token`，必須保留既有尚未失效之 `refresh_token`（合併後仍無 `refresh_token` 則拋 `ErrorCode.ACCESS_DENIED` 拒寫半殘憑證）。刷票若遇 `HTTP 400` 且 `error == "invalid_grant"`，原子刪除失效之 `credentials.json`（保留 `client_secret.json`）並拋出 `ErrorCode.ACCESS_DENIED` 指引重新登入（附註 GCP OAuth Testing 模式 7 天過期說明），絕不陷入背景無限重試風暴。
  3. **「憑證單飛 Task + 呼叫端無狀態串流 Transport」分工不變量**：Core 2.0 `ScopedVfs` 嚴格禁止 `gcp-support` 寫入呼叫端模組的 `storage.local://<caller>/`。因此權杖讀取與刷新統一由 `GCP_ENSURE_TOKEN_REF`（`@task(lock="gcp:auth", concurrency=ConcurrencyMode.SERIALIZE)`）單飛執行；而 HTTP REST、Multipart / Resumable `256 KiB` 分塊串流與 LRO 輪詢則封裝為 `yscb.gcp_support.sdk` 內的純標準庫無狀態 `GcpTransport`，直接運行於呼叫端進程與呼叫端自身的 `ctx.vfs` 權限內——零跨模組 VFS 越界、零大檔雙倍磁碟拷貝，且天然同時支援 Tier 0 同進程與 Tier 1 子進程模組。
  4. **冪等安全重試與選配配額專案標頭不變量**：自動指數退避重試嚴格限於冪等請求（`GET`、`HEAD`、`PUT`、`DELETE`，或附帶 `If-Match` / `If-Generation-Match`，或呼叫端顯式標記 `idempotent=True`）；**非冪等 `POST` / `PATCH` 預設絕不於 `5xx` 或網路逾時自動重試**，防止重複啟動遠端容器或重複產生翻譯計費。一般 REST 與串流請求之 `include_quota_project` 預設為 `False`（避免 Google Drive / Google Forms 等 Workspace API 因誤帶未啟用該服務的 GCP 專案而遭 `403 SERVICE_DISABLED`）；唯獨針對 GCP 長時間作業之 `GcpPollOperationRequest` 依 GCP 資源 API 慣例預設 `include_quota_project=True`（呼叫端仍可覆寫）。當 `include_quota_project=True` 且有效配額專案非空時自動注入 `X-Goog-User-Project` 標頭。
  5. **雙模輸出潔淨與零機密外洩不變量**：所有非互動 CLI 回傳 DTO 皆實作 `HumanRenderable` 與 `ExitCodeProvider`，於 `--json` 模式下由 Core `DataclassCodec` 直接序列化純淨結構化欄位，且任何輸出、日誌與例外摘要皆嚴禁包含 `access_token`、`refresh_token` 或 `client_secret` 明文。

- **模組目錄與內部 `L0 -> L4` 單向偏序分層拓撲**：

```text
yscb/source/gcp-support/
├── manifest.json                   # Tier 0 模組清單 (dependencies: core; pip_dependencies: {})
├── configurable/
│   └── config.project.json.tmpl    # 預設組態模板 (project_id, quota_project_id, http_timeout_sec)
├── contributes/
│   ├── gcp-support.json            # 自身基礎 oauth_scopes 預設空陣列
│   ├── knowledge-db.json           # 貢獻 GcpTransport、IncrementalScopes 詞條
│   └── agents-workflow.json        # 貢獻 HOW_TO_YSCB_MODULES / HOW_TO_CONFIG_MODULES 速查卡
├── assets/
│   ├── usage_guide.md
│   └── config_guide.md
├── sdk.py                          # [L0 公開契約層] DTO、例外、3 支公開 TaskRef 與無狀態 GcpTransport
├── module_entry.py                 # [L4 宣告式門面層] GcpSupportModule (auth 子群組與控制面 @task)
├── gcp_support/
│   ├── config.py                   # [L0] GcpSupportConfig 與 ExtensionPointSpec
│   ├── oauth_loopback.py           # [L1] S256 PKCE、單執行緒 127.0.0.1 Loopback HTTPServer 與授權碼交換
│   ├── credential_store.py         # [L2] config.local://@/ 原子讀寫與 refresh_token 合併保留
│   └── token_manager.py            # [L3] Scope 差集檢核、failed_access_token 去重刷新與 invalid_grant 止損
└── tests/
```

```mermaid
graph TD
    M["module_entry.py (L4 GcpSupportModule)"] --> TM["token_manager.py (L3 Single-Flight Refresh & Scope Gate)"]
    M --> OA["oauth_loopback.py (L1 Single-Thread Loopback PKCE)"]
    TM --> CS["credential_store.py (L2 config.local://@/ Atomic Store)"]
    TM --> OA
    CS --> CFG["config.py + sdk.py (L0 Pure Contracts & GcpTransport)"]
    OA --> CFG
```

#### 2.1.2 `Contributes 2.0` 擴充規格與最小組態契約

- **`ExtensionPointSpec` 與跨模組聚合讀取契約（`contributes/gcp-support.json`）**：下游模組放置 `contributes/gcp-support.json`（如 `{"oauth_scopes": ["https://www.googleapis.com/auth/drive"]}`），由 Core 2.0 `ExtensionPointSpec` 自動去重聚合：

```python
from core.surface.sdk import ExtensionPointSpec, MergeStrategy
from core.surface.sdk.advanced import AggregatedContributes

OAUTH_SCOPES_POINT = "oauth_scopes"

GCP_EXTENSION_POINTS: tuple[ExtensionPointSpec, ...] = (
    ExtensionPointSpec(
        name=OAUTH_SCOPES_POINT,
        payload_type=tuple[str, ...],
        merge_strategy=MergeStrategy.UNIQUE,
        description="Required Google OAuth 2.0 scope URLs contributed by installed modules.",
    ),
)

def load_contributed_oauth_scopes(agg: AggregatedContributes) -> tuple[str, ...]:
    if not agg.has_point(OAUTH_SCOPES_POINT):
        return ()
    return agg.decode_point(OAUTH_SCOPES_POINT, tuple[str, ...])
```

- 當新安裝下游模組導致 `required_scopes = set(load_contributed_oauth_scopes(ctx.load_contributes())) | set(req.required_scopes)` 超出 `granted_scopes` 時，`GCP_ENSURE_TOKEN_REF` 計算 `missing = sorted(required_scopes - set(granted_scopes))`，拋出 `YscbError(ErrorCode.ACCESS_DENIED)` 並列印缺少的 Scope 與單行修復指令 `yscb gcp auth login`。
- **強型別最小組態 `GcpSupportConfig`（5 欄位，區域類 YAGNI 欄位由下游自理）**：

| 組態欄位 | Python 型別 | 預設值 | 建議存放層級 | 用途說明 |
| :--- | :--- | :--- | :--- | :--- |
| `project_id` | `str` | `""` | `config.project.json` | 預設 GCP Project ID，供下游 GCP 資源型模組讀取 |
| `quota_project_id` | `str` | `""` | `config.project.json` | 計費與配額歸屬專案（空字串時自動回退採用 `project_id`） |
| `http_timeout_sec` | `float` | `30.0` | `config.project.json` | 單次 HTTP 連線與分塊讀寫逾時秒數（上下限 `1.0 ~ 600.0`） |
| `client_id` | `str` (`secret_field`) | `""` | `config.local.json` | 選配本機 OAuth Client ID（未設時讀取 `config.local://@/client_secret.json`） |
| `client_secret` | `str` (`secret_field`) | `""` | `config.local.json` | 選配本機 OAuth Client Secret（`SchemaExporter` 自動標記 `writeOnly` 脫敏） |

#### 2.1.3 公開契約門面 `yscb.gcp_support.sdk`（`sdk.py`）

- **強型別 DTO、具名續傳過期例外與 3 支公開 `TaskRef`**（所有 `Mapping` 預設透過 `MappingProxyType({})` 工廠提供，100% 通過 `DataclassCodec` 校驗）：
  - `GcpResumableSessionExpiredError(YscbError)`（`ErrorCode.TRANSPORT_LOST`，攜帶 `status_code` 404/410）
  - `EnsureTokenInput(required_scopes, failed_access_token, force_refresh)` -> `GcpAccessGrant(access_token, effective_quota_project_id, expires_at_ms, granted_scopes)`（`GCP_ENSURE_TOKEN_REF = "gcp-support.ensure_token"`）
  - `GcpRestRequest(method, url, params, headers, body, if_match_etag, include_quota_project=False, idempotent=None, required_scopes, timeout_sec)` -> `GcpRestResponse(status_code, headers, body, etag)`（`GCP_REST_CALL_REF = "gcp-support.rest_call"`）
  - `GcpPollOperationRequest(operation_url, include_quota_project=True, required_scopes, poll_interval_sec=2.0, max_poll_interval_sec=15.0, timeout_sec=1800.0)` -> `GcpOperationResult(name, metadata, response)`（`GCP_POLL_OPERATION_REF = "gcp-support.poll_operation"`）
- **無狀態串流傳輸器 `GcpTransport`**（定義於 `sdk.py`，運行於呼叫端 `TaskContext` 與 `ScopedVfs`）：
  - 方法：`request_json(ctx, req)`、`upload_stream(ctx, *, method, url, src_uri, content_type, metadata, mode="auto", chunk_bytes=4MiB, resume_session_uri, on_session_created, on_chunk_acked, include_quota_project=False, required_scopes, timeout_sec)`、`download_to_vfs(ctx, *, url, dst_uri, params, expected_sha256, include_quota_project=False, required_scopes, timeout_sec)`、`poll_operation(ctx, req)`。
  - **自動取票與併發 `401` 去重重試**：進程內快取 `GcpAccessGrant` 距到期 `< 60_000 ms` 或缺 Scope 時呼 `GCP_ENSURE_TOKEN_REF`；可重播請求遇 `HTTP 401` 攜帶 `failed_access_token` 單次去重刷票重試。
  - **三模通用串流上傳**：`chunk_bytes` 須為 `256 KiB` 正整數倍；`mode="auto"` 依 `<= 5 MiB` 選 `multipart`/`media`，`> 5 MiB` 或有 `resume_session_uri` 選 `resumable`；`PUT Content-Range: bytes */<total>` 探進度（`308` seek、`200/201` 直接回傳、`404/410` 拋 `GcpResumableSessionExpiredError`），每塊檢查 `cancel_token` 與 `< 60s` 預刷票。
  - **原子串流下載與 `finally` 清理**：暫存於 `storage.local://@/staging/{uuid4().hex}.part`，`finally` 保證 `0` 殘留；原稿規劃以 `try_get_physical_path` 搭配內建 `open(hp.value, "wb")` 串流寫入（詳見 §2.2 審批項 `A-01`：`dev check` `FORBIDDEN_RAW_OPEN` 攔截與 Core 串流寫入原語決策），核驗 `expected_sha256` 後 `ctx.vfs.move` 原子落盤並觸發 `ReadonlyPolicy` / `VfsEchoGuard`。

#### 2.1.4 OAuth 2.0 User 沙盒憑證匯入、Loopback PKCE、CLI 與下游場景

- **三種沙盒內合法憑證設定途徑**（`gcp-support.auth.login` 為 `DispatchMode.COLD_ONLY, interactive_tty=True, lock="gcp:auth"`）：
  1. 互動終端直接貼入 JSON（首登預設零落盤，記憶體驗 `"installed"` 後寫入 `config.local://@/client_secret.json`）。
  2. 本機組態寫入：`yscb config set gcp-support client_id <id> --local` 與 `client_secret`（或登入時改選互動輸入 ID + `getpass` Secret）。
  3. 工作區內受管路徑匯入：`--client-secret <workspace_uri_or_rel> [--rm-source]`（沙盒外路徑拋清晰指引；`--rm-source` 匯入後刪除工作區副本）。
- **CLI 3 子命令**：
  - `yscb gcp auth login [--client-secret <workspace_path>] [--rm-source] [--no-browser]`（`COLD_ONLY / interactive_tty=True / lock="gcp:auth"`）
  - `yscb gcp auth status`（`HYBRID / interactive_tty=False / 無鎖唯讀`，支援 `--json`，零機密明文）
  - `yscb gcp auth revoke`（`HYBRID / interactive_tty=False / lock="gcp:auth"`，最佳努力呼叫 `/revoke` 並刪本地 `credentials.json`，保留 `client_secret.json`）
- **單執行緒 Loopback HTTP Server 護欄**：`HTTPServer(("127.0.0.1", 0), ...)` 零背景執行緒，總截止 `180s`（逾時拋 `TASK_TIMEOUT`），`server.timeout = min(1.0, remaining)` 輪詢 `handle_request()` 並檢 `cancel_token`；忽略 `/favicon.ico` 回 `204`；`secrets.compare_digest` 驗 `state`；純靜態 HTML 附 `CSP: default-src 'none'`；`finally: server.server_close()` 保 `0 ResourceWarning`。
- **下游四場景對接**：`gdrive-workspace`（`drive`, quota=`False`）、批次文檔翻譯（`cloud-translation` + `devstorage.read_write`, quota=`True`）、遠端運行容器（`cloud-platform`, quota=`True`）、Google Forms（`forms.body` + `forms.responses.readonly`, quota=`False`）。
- **必測驗收門檻**：(1) `dev check gcp-support --strict` 0 豁免 + `DataclassCodec` 往返 + `-W error::ResourceWarning` 0 警告；(2) 憑證跨模組 `ACCESS_DENIED`、沙盒外 `--client-secret` 引導、`--rm-source` 清理、`auth status --json` 零外洩；(3) `refresh_token` 保留、Scope 聯集、併發相同 `failed_access_token` 僅刷 1 次；(4) 下載斷線／雜湊不符 `0` `.part` 殘留、過期續傳拋 `GcpResumableSessionExpiredError`、非冪等 `POST` 503 不重發、Loopback `/favicon.ico` 抗噪。

### 2.2 母倉實體源碼審批核驗（Codebase Audit Findings）

針對 `yscb/source/core/` 與 `yscb/source/dev/` 現況進行靜態符號與規則核驗，確認以下實證結果：

#### 已驗證完全相容項目
- `ExtensionPointSpec`（`yscb/source/core/core/metadata/contributes/spec.py`）與 `AggregatedContributes.has_point / decode_point`（`aggregator.py`）簽名、`MergeStrategy.UNIQUE` 100% 吻合。
- `SDK_PURITY_VIOLATION`（`yscb/source/dev/dev/ast_rules.py:470`）明確允許 `sdk.py` 匯入 Python 標準庫（含 `urllib.*`、`hashlib` 等）與 `core.surface.sdk(.advanced)`，只要不匯入自身內部包 `gcp_support.*` 即可（亦支援拆為 `sdk/` 目錄包）。
- `config.local://gcp-support/` 受 `ScopedVfs._MODULE_READ_ISOLATED_SCHEMES` 雙向讀寫隔離；`ErrorCode.{TRANSPORT_LOST, STORAGE_CORRUPT, TTY_REQUIRED, ACCESS_DENIED}`、`secret_field`、`DispatchMode.{COLD_ONLY, HYBRID}`、`interactive_tty=True`、`ScopedVfs.open_read / try_get_physical_path / move` 皆已存在於 Core 2.0。

#### 審批檢出之必須對齊項目（進入實作前須拍板）

| 編號 | 嚴重級別 | 原稿設計點 | 母倉實證衝突與根因 | 建議修訂方案 |
| :--- | :--- | :--- | :--- | :--- |
| **A-01** | **P0（`dev check` 必敗）** | §3.2 `GcpTransport.download_to_vfs` 使用內建 `open(hp.value, "wb")` 串流寫入暫存檔 | `dev/ast_rules.py:1089` 硬禁任何裸 `open()` / `io.open` / `builtins.open`（`FORBIDDEN_RAW_OPEN`，零豁免）；且 `ScopedVfs` 目前無串流寫入原語（僅 `open_read` / `write_bytes`） | **建議於 `core` 新增 `ScopedVfs` 串流寫入原語**（如 `open_write` / `write_stream`，內建權限檢查、防穿越、原子 `.tmp -> os.replace` 與 `VfsEchoGuard`），讓 `gcp-support` 0 豁免通過 `dev check` 並支援 GB 級低記憶體下載 |
| **A-02** | **P0（`dev check` 必敗）** | §4.1 `gcp-support.auth.login`（`interactive_tty=True`）於終端提示與讀取多行貼入 JSON | `dev/ast_rules.py:1028-1094` 硬禁 `builtins.input`、`sys.stdin`、`builtins.print`、`sys.stdout.write`（`FORBIDDEN_DAEMON_KILLER` / `FORBIDDEN_PRINT`，無 `interactive_tty` 例外） | **建議於 `core` 的 `TaskContext` 新增受控 TTY I/O 原語**（如 `ctx.tty_write` / `ctx.tty_read_line` / `ctx.tty_read_secret`，非 `interactive_tty` 任務呼叫自動拋 `TTY_REQUIRED`），徹底合規且便於單元測試注入假終端 |
| **A-03** | **P1（Import / 類別簽名失配）** | §2.1 / §3.1 寫 `from core.surface.sdk import AggregatedContributes, JsonObject, JsonValue`；§1.3 分設 `GcpSupportConfig` + `GcpLocalSecretConfig` | ① `AggregatedContributes` 與 `JsonValue` 位於 **`core.surface.sdk.advanced`**；`JsonObject` 目前未匯出於 SDK（建議 `sdk.py` 改用 `Mapping[str, JsonValue]` 或於 `core.surface.sdk.advanced` 補匯出）。② `Module` 僅接受單一 `config_type`（`declarative.py:1258`） | 修正 import 來源至 `core.surface.sdk.advanced`，並合併為單一 `GcpSupportConfig`（以 `secret_field()` 標註 `client_id` / `client_secret`） |
| **A-04** | **P1（權限原語缺口）** | §1.2 / §4.1 要求以 `0o600` 原子權限寫入 `config.local://@/client_secret.json` 與 `credentials.json` | `ScopedVfs.write_bytes` 目前僅支援 `executable: Optional[bool]`，無 `owner_only` / `mode` 參數 | 建議於 `core` 的 `ScopedVfs.write_bytes`（或對 `config.local://` 預設）支援 POSIX `0o600` 原子建檔權限，避免寫後再 `chmod` 競態窗 |
| **A-05** | **P2（文檔路徑與 CLI 筆誤）** | 原稿寫 `core_v2/yscb/source/gcp-support/`、`yscb config set gcp-support.client_id <id> --local`、`dev check 34 條規則` | 2.0 已晉升至根目錄 `yscb/source/gcp-support/`；`yscb config set` 實測語法為 3 位置參數 `yscb config set <module> <key> <value> --local`；`dev/checker.py` 現行共 46 條規則 | 實作與文檔／錯誤提示全面對齊現行路徑與 CLI 語法 |

---

## 3. 結論與後續建議 (Conclusion & Next Steps)

- **核心結論**：`gcp-support 2.0` 之架構設計（OAuth 2.0 User 單一模型、`config.local://` 憑證雙向隔離、單飛刷票 + 呼叫端無狀態 `GcpTransport`、冪等防重試與增量 Scope 聚合）邏輯高度收斂且無設計缺口；惟對照母倉真實實作檢出 **2 項 P0 級 `core` 基座能力缺口（`A-01` VFS 串流寫入、`A-02` 受控 TTY 互動 I/O）** 與 **2 項 P1 級契約對齊項（`A-03` SDK import / 單一 `config_type`、`A-04` `0o600` 權限原語）**，須先拍板是否納入前置 `core` 擴充子計畫，再啟動 `gcp-support` 實作。
- **後續建議**：
  1. 針對審批清單 `A-01 ~ A-04` 與開發者拍板確認（建議先以小型前置子計畫補齊 `core` 必要 SDK 原語，確保 `gcp-support` 與 `gdrive-workspace` 100% 零豁免通過 `dev check --strict`）。
  2. 待 `R01` 與 `R02` 兩份設計審批全數拍板後，依依賴 DAG 順序（`core` 最小基座補齊 $\to$ `gcp-support` $\to$ `gdrive-workspace`）以 `aw.batch` 或 `aw.sub-plan` 正式交付。

- **拍板紀錄（2026-12-27）**：開發者已明確授權先於 `core` 補齊 `A-01`（`ScopedVfs` 串流寫入原語）、`A-02`（`TaskContext` 受控 TTY 互動 I/O 原語）與 `A-04`（`config.local://` / `owner_only` POSIX `0o600` 原子權限原語），並於 `gcp-support 2.0` 實作對齊 `A-03`（`core.surface.sdk.advanced` 匯入與單一 `GcpSupportConfig`）與 `A-05`（路徑與 CLI 語法）。

- [x] 確認開發者對 `gcp-support 2.0` 設計規格與審批項（`A-01`～`A-05`）之拍板
