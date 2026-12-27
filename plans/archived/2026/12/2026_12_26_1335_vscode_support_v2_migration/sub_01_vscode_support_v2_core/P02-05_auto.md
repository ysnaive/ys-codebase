# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2026-12-26  
> **上游規格**：[P01_requirements_spec.md](./P01_requirements_spec.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  1. **`core` 唯讀遙測增補 (`CORE-ADD-01/02`)**：
     - `PeriodicTriggerLoop` 維護記憶體內 `_last_done_utc` 並提供無磁碟 I/O 之 `snapshot_schedules()`；`WorkspaceDaemon.snapshot_status()` 彙整 `daemon_rss_mb`、`total_in_flight_tasks`、`active_background_turns`、`queued_background_events` 與 `periodic_schedules` 寫入 `DaemonStatusSnapshot`。
     - `ConfigStore.inspect_module_layers()` 於 `_guard` 鎖內萃取 `project_layer`（脫敏）、`local_layer`（剔除 `secret_field`）與 `configured_local_secrets`（排序點分路徑），由 `config_inspect()` 按 `caller_mod` 與 `cross_ws` 隔離放行。
  2. **`vscode-support 2.0` Python 半部（`L0 -> L4` 單向 DAG）**：
     - `L0 sdk.py`（零 I/O 公開契約 + `ViewProtocol v1` + `VSCODE_EXTENSION_POINTS` + `TaskRef`）
     - `L1 jsonc.py`（Token-Preserving 頂層 JSONC 修補）＆ `stub_bridge.py`（Regular Package `typings/yscb/` 雙形態鏡像與 `stubPath`/`extraPaths`）
     - `L2 schema_projector.py`（消費 `core.schema.inspect` 與 `json_schemas` 物化 `.vscode/schemas/`）＆ `ext_synthesizer.py`（四步原子物化 `.vscode/extensions/yscb-vscode/` + `yscb-workspace.json` + `"extensionKind": ["workspace"]`）
     - `L3 workspace_sync.py`（期望狀態對帳 `status`/`sync`/`revert` + `validate_contributes_and_bundle`）
     - `L4 module_entry.py`（CLI 3 子命令、3 `@on_event`、`dev` 驗證器任務）
  3. **`vscode-support 2.0` TS 路線 A 本地擴充（`extension_src/` -> `assets/extension/dist/extension.js`）**：
     - `rpcClient.ts`（四態機、`workspace_root` 同端校驗、Protocol v2 Frame 編解碼、奇數 `stream_id`、零 Idle TTL 污染背景呼叫）
     - `offlineStore.ts`（短句柄讀取靜態契約、離線快照與位元組安全 `.jsonl` + `profiler_summary` 雙源合併）
     - `safetyRouter.ts`（兩階段 `SemanticUri` `realpathSync` 沙盒、`pythonExe` 四階實跑探針、雙級環境淨化、`createTerminal` PTY + `execFile` 無頭執行器）
     - `viewCoordinator.ts`（3 內建樹、貢獻樹／狀態列／Problems、350ms debounce + Single-Flight + `visible` + `<=4` 併發上限）
     - `configWebview.ts`（Nonce CSP 雙層表單、休眠零喚醒直讀、`JSON.stringify`、`writeOnly: true` 機密零 `argv` 喚醒 RPC 寫入）
     - `extension.ts`（啟動協調、焦點節流、雜湊異動非阻斷 `[Reload Window]` 提示）
- **測試策略歸類**：`功能擴充（core） + 新建業務（vscode-support）` →
  - `yscb/source/core/tests/_runtime_daemon_suite.py`：擴充 `DaemonStatusSnapshot` 5 欄遙測與 `periodic_schedules` 斷言（FR-01）。
  - `yscb/source/core/tests/_cli_e2e_suite.py`（及/或 `test_metadata_packaging.py`）：擴充 `core.config.inspect` 雙層溯源與跨模組/跨倉隔離、機密剔除測試（FR-02）。
  - `yscb/source/vscode-support/tests/test_jsonc_and_projector.py`（新建）：覆蓋 JSONC 註解/逗號/尾逗號/損毀拒寫、Regular Package SDK 橋接、`stubPath` 衝突、Schema 投影與孤兒清理、`sync`/`revert` 冪等性與自身移除（FR-03~08、EC-01/02/09/10）。
  - `yscb/source/vscode-support/tests/test_ext_synthesizer.py`（新建）：覆蓋四步原子物化、`"extensionKind": ["workspace"]`、`CONTRIB_ID_PATTERN` 攔截、分離式 `uri_mounts`、`sync_local_extension=False` 反向清理與 `dev check` 驗證器（FR-03/07/08、EC-02/09）。
  - `yscb/source/vscode-support/tests/test_bundle_sync.py`（新建）：雙閘門校驗 `extension_src/` 源文件樹 SHA-256 與 `assets/extension/bundle_manifest.json` 同步、`< 200 KiB` 體積與 Node.js TS 單元測試（覆蓋 `rpcClient`、`offlineStore`、`safetyRouter`、`viewCoordinator`、`configWebview` 全部 EC-03~08/10）。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/execution/daemon/service.py` | Modify | `CORE-ADD-01`：`PeriodicTriggerLoop.snapshot_schedules()` + `DaemonStatusSnapshot` 5 欄遙測 |
| `yscb/source/core/core/metadata/config/matrix.py` | Modify | `CORE-ADD-02`：`ConfigStore.inspect_module_layers()` 雙層萃取與機密剔除 |
| `yscb/source/core/core/surface/bootstrap/system_groups.py` | Modify | `CORE-ADD-02`：`config_inspect` 按呼叫者隔離回傳 `project_layer`/`local_layer`/`configured_local_secrets` |
| `yscb/source/core/tests/_runtime_daemon_suite.py` | Modify | 補齊 `CORE-ADD-01` 快照遙測測試 |
| `yscb/source/core/tests/_cli_e2e_suite.py` | Modify | 補齊 `CORE-ADD-02` 雙層溯源與隔離測試 |
| `yscb/source/vscode-support/{manifest.json,.yscbignore,README.md}` | New | Tier 0 清單、`.yscbignore`、下游用戶手冊 |
| `yscb/source/vscode-support/configurable/config.project.json.tmpl` | New | 預設專案組態模板 |
| `yscb/source/vscode-support/contributes/{core,dev,vscode-support,knowledge-db,agents-workflow}.json` | New | 5 份標準宣告式貢獻契約 |
| `yscb/source/vscode-support/assets/{usage_guide.md,config_guide.md}` | New | 下游速查與組態引導資產 |
| `yscb/source/vscode-support/assets/extension/{bundle_manifest.json,dist/extension.js,resources/yscb-activity.svg}` | New | 預編譯零依賴本地擴充資產包（`< 200 KiB`） |
| `yscb/source/vscode-support/{sdk.py,module_entry.py}` | New | `L0` 公開 SDK 契約與 `L4` CLI/Event/Validator 入口 |
| `yscb/source/vscode-support/vscode_support/{__init__,jsonc,stub_bridge,schema_projector,ext_synthesizer,workspace_sync}.py` | New | `L1`~`L3` 靜態投影、JSONC、橋接、合成與對帳引擎 |
| `yscb/source/vscode-support/extension_src/{package.json,tsconfig.json,build.mjs,src/*.ts,test/*.mjs}` | New | TS 本地擴充源碼、確定性 `esbuild` 打包與 Node.js 單元測試 |
| `yscb/source/vscode-support/tests/{__init__,test_jsonc_and_projector,test_ext_synthesizer,test_bundle_sync}.py` | New | Python 邏輯／整合／Bundle 同步與 TS 測試橋接 |

- **ADR-01（路線 A 本地擴充 + `"extensionKind": ["workspace"]`）**：摒棄全域 `.vsix`，由 `vscode-support` 每工作區獨立合成 `package.json` 並強制遠端容器同域執行，確保多版本專案零衝突與 Dev Container 免埠轉發。
- **ADR-02（`PeriodicTriggerLoop` 記憶體 `_last_done_utc` 零 I/O 快照）**：`snapshot_schedules()` 直接自記憶體快取與 `_cond` 讀取 `last_completed_utc_ms` 與 `next_due_in_sec`，避免在 `CONTROL_STATUS` 高頻心跳熱路徑觸碰磁碟。
- **ADR-03（選配 `dev` 驗證器結構相容 DTO）**：因 `dev` 列於 `manifest.json` `"optional"`，`vscode-support` 不直接匯入 `yscb.dev.sdk`，於內部以 wire-compatible dataclass 承接 `CheckValidatorInput`/`CheckValidatorOutput`（比照 `agents-workflow` 慣例）。

---

## 3. 介面與例外契約規格 (P03)

> **Signature-Only**：僅列公開／跨模組型別簽名、輸入輸出 DTO 與例外契約，不含函式體實作碼。

```python
# --- CORE-ADD-01 (core/execution/daemon/service.py) ---
class PeriodicTriggerLoop:
    def snapshot_schedules(self) -> tuple[JsonObject, ...]: ...

@dataclass(frozen=True, slots=True)
class DaemonStatusSnapshot:
    # ... existing fields ...
    daemon_rss_mb: float = 0.0
    total_in_flight_tasks: int = 0
    active_background_turns: int = 0
    queued_background_events: int = 0
    periodic_schedules: tuple[JsonObject, ...] = ()

# --- CORE-ADD-02 (core/metadata/config/matrix.py) ---
@dataclass(frozen=True, slots=True)
class ModuleConfigLayersSnapshot:
    project_layer: MutableJsonObject
    local_layer: MutableJsonObject
    configured_local_secrets: tuple[str, ...]

class ConfigStore:
    def inspect_module_layers(
        self, module_id: ModuleId, *, schema_cls: Optional[type[object]] = None
    ) -> ModuleConfigLayersSnapshot: ...

# --- vscode-support 2.0 Public SDK (yscb/source/vscode-support/sdk.py) ---
VIEW_PROTOCOL_VERSION: Final[int] = 1
MAX_VIEW_TREE_DEPTH: Final[int] = 12
MAX_VIEW_TOTAL_NODES: Final[int] = 1000
CONTRIB_ID_PATTERN: Final[re.Pattern[str]]
def validate_contrib_identifier(raw: str, *, label: str) -> str: ...

class VscodeSupportConfig: ...
class QuickPickItemSpec: ...
class ViewActionSpec: ...
class ContributedViewSpec: ...
class ContributedStatusBarSpec: ...
class JsonSchemaBindingSpec: ...
class ContributedDiagnosticsSpec: ...
VSCODE_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]]

class ViewNodeCommand: ...
class ViewNode: ...
class ViewTreeResponse: ...
class StatusBarBadgeResponse: ...
class WorkspaceDiagnosticItem: ...
class WorkspaceDiagnosticsResponse: ...
class VscodeSyncInput: ...
class VscodeProjectionReport(HumanRenderable): ...

VSCODE_STATUS_REF: Final[TaskRef[Empty, VscodeProjectionReport]]
VSCODE_SYNC_REF: Final[TaskRef[VscodeSyncInput, VscodeProjectionReport]]
VSCODE_REVERT_REF: Final[TaskRef[Empty, VscodeProjectionReport]]
```

- **錯誤與例外契約**：
  - `ErrorCode.CONFIG_INVALID`：`.vscode/settings.json` 非頂層 JSON 物件、語法損毀或未閉合括號／字串時拒寫拋出；非法 `VscodeSupportConfig.status_poll_ms` 或非法 `CONTRIB_ID_PATTERN` 識別碼拋 `ValueError`（編譯／驗證器回報 `FAIL`）。
  - `ACCESS_DENIED`（TS `safetyRouter`）：未綁定 `@/`、`..`、`:`、控制字元、禁止協定、越界／懸空 Symlink、兄弟前綴路徑或機密黑名單一律攔截。
  - `DAEMON_RESTARTED`（TS `rpcClient`）：`boot_id` 換代遞增 `connectionEpoch` 拒絕舊在途 Promise；異端 `workspace_root` 0 次建連維持 `SLEEPING`。
  - 機密寫入防線：`safetyRouter` 嚴禁 `isSecret === true` 走 CLI `argv`，否則立即拋錯阻斷。
- **Bottom-Up 實作順序**：
  1. `CORE-ADD-01` & `CORE-ADD-02`（`core` 源碼 + 測試 + `dev build/install core@build`）
  2. `vscode-support` `L0 sdk.py` + `manifest.json` + `.yscbignore` + `configurable/` + `contributes/`
  3. `vscode-support` `L1`（`jsonc.py`、`stub_bridge.py`）→ `L2`（`schema_projector.py`、`ext_synthesizer.py`）→ `L3`（`workspace_sync.py`）→ `L4`（`module_entry.py`）
  4. `extension_src/` 完整 TS 模組（`safetyRouter` → `rpcClient` → `offlineStore` → `viewCoordinator` → `configWebview` → `extension`）與 `build.mjs` 產出確定性 `assets/extension/dist/extension.js` + `bundle_manifest.json`
  5. 下游文檔（`README.md`、`assets/{usage_guide,config_guide}.md`）與完整 Python + TS 單元／整合測試
  6. Pre-UX 盲眼靜態審查 → `dev check --all --strict` & `dev test core vscode-support --all-scopes` → `@build` 熱部署與 `P06_test_plan.md`

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：
  - **風險 1（Node/esbuild 打包漂移與 `dev check` 跨層違規）**：透過 `.yscbignore` 隔離 `extension_src/` 與 `node_modules/`，並由 `test_bundle_sync.py` + `validate_contributes_and_bundle` 雙閘門鎖定源碼 SHA-256；Python 半部 100% 走 `ScopedVfs` 零 `pathlib`/`os.path`/`subprocess`/`Any`。
  - **風險 2（RPC 協定細節偏差導致 Extension 連不上真 Daemon）**：嚴格對齊 `channel.py` 4-byte Big-Endian 長度頭、`protocol: 2`、`CONTROL_ACK` `meta.req_id` 匹配與 `DaemonRpcInvokeEnvelope` 欄位，並於測試以真實本機 loopback 伺服器（或真實 Daemon）驗證握手與呼叫。
  - **風險 3（`dev` 選配依賴與 `manifest.json` 唯讀鎖）**：`vscode-support` 不直接匯入 `yscb.dev.sdk`；`manifest.json` 建立後依 `dev manifest` 維護，不留存三份自動生成契約檔。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/core/{spec,reference,execution,surface}.md`、`docs/vscode-support/{README,spec,reference,architecture,DESIGN_NOTES}.md` | Modify / New | 同步 `CORE-ADD-01/02` 契約與新建 `vscode-support 2.0` 7 類文檔（留待 `kdb.sync-docs` / `code.p07` 落地與 `kdb docs check --strict` 驗證） |
| **隨包下游文檔** | `yscb/source/vscode-support/{README.md,assets/usage_guide.md,assets/config_guide.md}` | New | 面向下游使用者之 CLI、組態、路線 A 啟用與 `Contributes 2.0` 擴充點使用手冊（同步於 `code.p05` 落檔過 `dev check`） |
| **微觀 (Docstrings)** | `yscb/source/core/...` 與 `yscb/source/vscode-support/**/*.py` | Modify / New | 完整公開 API Docstring 與 Why-Driven 註解（禁殘留工單編號） |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：實作 `CORE-ADD-01`（`DaemonStatusSnapshot` 5 欄遙測與 `PeriodicTriggerLoop.snapshot_schedules()`）與 `CORE-ADD-02`（`ConfigStore.inspect_module_layers()` 與 `config_inspect` 隔離）並補齊 `core` 測試驗證（對應 FR-01、FR-02）
- [x] **TASK-02**：建立 `vscode-support 2.0` 骨架、`L0 sdk.py`、5 份 `contributes/*.json`、組態模板與下游文檔（對應 FR-03、NFR-01、NFR-06）
- [x] **TASK-03**：實作 `L1`~`L4` Python 半部（`jsonc.py`、`stub_bridge.py`、`schema_projector.py`、`ext_synthesizer.py`、`workspace_sync.py`、`module_entry.py`）（對應 FR-04~FR-08、EC-01/02/09/10、NFR-02/03/05）
- [x] **TASK-04**：實作 `extension_src/` TypeScript 本地擴充（`safetyRouter.ts`、`rpcClient.ts`、`offlineStore.ts`、`viewCoordinator.ts`、`configWebview.ts`、`extension.ts`、`build.mjs`）並編譯產出確定性 `assets/extension/`（對應 FR-09~FR-12、EC-03~08/10、NFR-01/03/04）
- [x] **TASK-05**：撰寫 `test_jsonc_and_projector.py`、`test_ext_synthesizer.py`、`test_bundle_sync.py` 與 Node.js TS 單元測試，執行 `dev check --all --strict` 與受影響模組全量回歸（對應全部 FR/EC/NFR）
- [x] **TASK-06**：派發 Pre-UX 唯讀盲審子代理審查全部異動並修補確認缺陷（5 項 Must Fix + 2 項程式碼建議全數修補重驗），完成 `core@build` 熱部署與 `vscode-support@build` 封包驗證
- [x] **TASK-DOC**：同步更新新增／異動公開介面 Docstrings 與 Why-Driven 註解（中觀 `docs/` 留待 `kdb.sync-docs` / `code.p07` 對齊）

> **BACKPROP 鐵律**：凡偏差等級為 `Major` 或 `Critical`，必須同步回寫本檔 §2/§3 並於下表「處置方式與同步狀態」明確標註 **`已回寫`**。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | `core` 架構 AST 測試禁止公開方法回傳匿名 3-tuple，故 `ConfigStore.inspect_module_layers` 改回傳具名不可變 `ModuleConfigLayersSnapshot` | 已回寫 §3 簽名 |
| TASK-06 | Minor | Pre-UX 盲審發現 TS 端 5 項協定／接線缺陷（`--cold --json` `TaskOutcome` 解包、`profiler_summary.by_task`/`trace_id` 對齊、`status_bar`/`diagnostics` 接線、`core.*` CLI 前綴剝離、Config GUI 雙層顯示與 `array`/`object` JSON 解析） | 已全數修補、重編 `dist/extension.js`（42,935B）並補齊 TS 測試驗證 |
