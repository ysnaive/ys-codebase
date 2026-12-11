# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 模組公開 SDK 單向純淨拓樸引用、啟動器鎖檔原地回退與 @periodic 持久化收尾補強  
> 建立日期：2026-12-11  
> 所屬主計畫：無（獨立 Full Track 計畫）  
> 狀態：Completed  
> 模型：Gemini 4 Neon (High)  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `yscb.<mod>.sdk` 虛擬命名空間與直接依賴 DAG 門禁 | `ProtectedModuleLoader` 與 `_ScopedModuleFinder` 支援透過 `from yscb.<mod_pkg>.sdk import ...`（`-` 正規化為 `_`，支援 `sdk.py` 與 `sdk/__init__.py` 子模組）載入模組公開契約；呼叫模組 `B` 僅可匯入自身（`A == B`）或 `ModuleDescriptor.direct_dependencies`（源自 `manifest.dependencies` 與已安裝 `manifest.optional`）中之直接上游 `yscb.<A>.sdk`，跳層遞移與未宣告依賴一律拋 `ImportError`；Tier 0 與 Tier 1 Worker（經 `WorkerBootstrapConfig` 傳遞直接上游目錄與依賴映射）雙端一致，且絕不覆寫或污染宿主 `sys.modules["yscb"]`。 | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-02** | 公開 `sdk` 純契約憲法守門與重載連動 | 載入於 `yscb.<mod>.sdk` 之程式碼受純契約匯入守門限制：僅允許匯入 Python 標準庫（`sys.stdlib_module_names`／builtin，排除宿主控制面）、`core.surface.sdk`、`core.foundation.{primitives,errors}`、自身 `sdk/` 內部子模組與自身直接上游 `yscb.<dep>.sdk`；嚴禁匯入自身私有實作（`_yscb_mod_*` 或越出 `sdk/` 之相對匯入）與任何第三方 `pip_dependencies`（違規拋 `ImportError`）；偵測到 SDK 循環依賴即阻斷；上游模組重載或卸載時連帶失效其 SDK 快取並沿反向依賴 DAG 失效受影響下游槽位（對齊 `reload_all`）。 | P0 | [P00:DR-02] |
| **FR-03** | `yscb.py` Windows 鎖檔原地同步回退與 `contracts.py` 對齊 | `core_v2/yscb.py` `_deploy_core_from_provider` 於 `os.replace(target_dir, backup_dir)` 遇 `PermissionError` 時，自動降級為「同目錄寫入探針 + 備份清單 + 逐檔原子覆寫＋清理多餘舊檔＋異常時依備份回滾」原地同步，全程防 Symlink/Reparse；同步修正 `contracts.py:1718` `ModuleDescriptor.venv_group` 檢查為 `lower().startswith("mod_")`。 | P1 | [P00:DR-04] |
| **FR-04** | `@periodic` UTC 持久化基準、長週期 Idle TTL 豁免與背景錯誤明細 (`TODO-37`) | `PeriodicTriggerLoop` 支援將各 `@periodic` 任務上次完成之 UTC epoch 原子持久化至 `.cache/daemon/periodic_state.json`（重啟未到期續等剩餘秒數、逾期即補跑一次、時鐘大幅回撥安全夾限）；當存在至少一個已啟用且 `interval > eff_idle_ttl` 之長週期任務時，Daemon 自動豁免 Idle TTL 停機並於 `DaemonStatusSnapshot` 回傳 `idle_ttl_remaining_sec=None`（停用該長週期任務後恢復 TTL；短週期 `interval <= eff_idle_ttl` 維持既有到期契約）；`WorkspaceDaemon` 維護獨立只讀環形緩衝（上限 16 筆，已脫敏）於 `DaemonStatusSnapshot.recent_background_errors` 與 `yscb daemon status` 呈現，不破壞 `drain_background_errors()`。 | P1 | [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 宿主進程已 `import yscb`（如測試 `launcher_mod`）時，業務模組執行 `from yscb.ast.sdk import ...` 或 `import yscb.ast.sdk` | 業務模組透過 `_global_dunder_import` 導向內部隔離虛擬容器，完全不讀取亦不修改宿主 `sys.modules["yscb"]` |
| **EC-02** | `sdk.py` 試圖匯入第三方 `pip` 套件、自身私有實作、`core.surface.bootstrap` 或循環依賴 `yscb.<B>.sdk -> yscb.<A>.sdk` | 立即拋出 `ImportError`，不留殘缺半初始化條目於 SDK 快取 |
| **EC-03** | 上游 `ast` 重載或更新 `sdk.py` 後，已載入之下游 `knowledge-db` 槽位仍持舊版 DTO class | 重載觸發反向依賴 DAG 失效清理，下次調用重新載入新版 `yscb.ast.sdk` 與 `knowledge-db` 槽位，零 class 身分漂移 |
| **EC-04** | `yscb.py` 原地覆寫 `.modules/core` 中途遇唯讀檔或單檔寫入失敗，或目錄內藏有 Symlink/Reparse | 寫入前拒絕 Symlink/Reparse；寫入前於 Windows 剝除唯讀位；中途失敗依已備份檔案清單完整回滾並清除新建殘留檔 |
| **EC-05** | `.cache/daemon/periodic_state.json` 損毀／為 Symlink／系統時鐘大幅回撥，或長週期任務運行中遭組態停用 | 損毀或 Symlink 時 fail-open 忽略狀態檔（安全退回即時排程）絕不崩潰；回撥超過 `interval` 夾限為立即觸發；停用長週期任務後 Idle TTL 重新生效 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 依賴與門面鎖定 | 嚴守 6 域單向 DAG、零 `Any`/`print`/`getattr`/`# type: ignore`/`SyntaxWarning`/`ResourceWarning`、`core.surface.sdk` 維持精確 53 符號 + `sdk.advanced` 38 符號 |
| **NFR-02** | 潔淨室與零殘留 | 零修改 1.x `ys_codebase/source/**`、`docs/**` 與 `.vscode/settings.json`；全 9 大驗證套件於 Linux Python 3.12 `-B` 與 `-O -B` 雙模 100% 通過 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]` Gate 0 活規格 1:1 對齊**：`ModuleDescriptor`、`WorkerBootstrapConfig`、`ProtectedModuleLoader`、`PeriodicTriggerLoop` 與 `DaemonStatusSnapshot` 皆屬 Active Living Spec 公開契約，簽名異動必須同步更新 `execution/runtime.md` 與 `execution/daemon.md` 且保留全選填預設值向下相容。
- **`[!NOTE]` `RC-04` / `RC-05` 短 Idle TTL 契約**：既有 E2E 測試於 `ttl_override_sec=1.5` 下啟用 `interval=0.10` 短週期任務並斷言 Idle TTL 正常停機，因此長週期豁免條件嚴格限定為 `interval > eff_idle_ttl`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[C-1] Manifest(dependencies + optional) -> factory.py -> ModuleDescriptor(direct_dependencies)
        -> Tier 0: ProtectedModuleLoader / LocalModuleSlotRegistry (SDK Registry + Reverse-DAG Reload)
        -> Tier 1: WorkerBootstrapConfig(sdk_catalog) -> worker_entry.py -> ProtectedModuleLoader
        -> _global_dunder_import("yscb.<mod>.sdk") -> DAG Check + Pure-Contract Guard -> Isolated Virtual Cache

[C-2] yscb.py _deploy_core_from_provider -> _replace_with_nt_retry -> PermissionError
        -> _sync_core_dir_in_place_with_rollback (write-probe -> backup -> atomic write -> prune -> rollback)

[C-3] WorkspaceDaemon -> PeriodicTriggerLoop(state_path=.cache/daemon/periodic_state.json)
        -> has_long_period_task(eff_idle_ttl) -> IdleTtlMonitor exemption gate
        -> _recent_bg_errors deque(16) -> DaemonStatusSnapshot.recent_background_errors -> core.daemon.status
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/execution/runtime/contracts.py` | Modify | `ModuleDescriptor` 新增 `direct_dependencies: tuple[ModuleId, ...] = ()`；修正 `venv_group.lower().startswith("mod_")` |
| `core_v2/source/core/core/execution/runtime/wire.py` | Modify | 新增不可變 `ModuleSdkCatalogEntry` 並於 `WorkerBootstrapConfig` 新增 `sdk_catalog: tuple[ModuleSdkCatalogEntry, ...] = ()` |
| `core_v2/source/core/core/execution/runtime/__init__.py` | Modify | 匯出 `ModuleSdkCatalogEntry`（並加入 `module_slot._FORBIDDEN_BUSINESS_RUNTIME_ATTRS` 禁止業務碼直引控制面型別） |
| `core_v2/source/core/core/execution/runtime/module_slot.py` | Modify | 實作 `yscb.<mod>.sdk` 隔離載入（以唯一內部名 `_yscb_v2_sdk_<ws_hash>_<mod_pkg>_<gen>` 註冊於 `sys.modules` 供 `DataclassCodec` 解析 PEP 563，絕不碰 `sys.modules["yscb"]` 且禁直引 `_yscb_v2_sdk_*`；空 `fromlist` 回傳單次授權殼物件防跨模組洩漏）、直接依賴 DAG 門禁、純契約守門、循環偵測、失效清理（含 `DataclassCodec.evict_module_prefix`）與反向依賴展開 |
| `core_v2/source/core/core/execution/runtime/{route_index,turn_session,worker_pool,worker_entry,dispatcher}.py` | Modify | 以全工作區（Tier 0+1）descriptors 統一註冊 `sdk_catalog` 並透傳至 `HotWorkerPool`、`OneShotVenvHost`（`turn_session.py`）與 `worker_entry.py`；`worker_pool.py` 保留 `direct_dependencies` 且群組指紋納入上游 `sdk` 檔；`dispatcher.reload_affected_modules` 先沿反向依賴 DAG 展開受影響跨 Tier 下游再停機／卸載 |
| `core_v2/source/core/core/surface/bootstrap/{factory,system_module}.py` | Modify | `factory.py` 填入 `ModuleDescriptor.direct_dependencies` 並於 `ensure_installed_tasks_indices`（Tier 0 與 `_TIER1_COMPILE_INDEX_SNIPPET`）注入全工作區 `sdk_catalog`；`system_module.py` `daemon_status` 輸出 `recent_background_errors`（非 core／跨倉調用比照 `profiler_summary` 遮蔽） |
| `core_v2/source/core/core/execution/daemon/service.py` | Modify | `PeriodicTriggerLoop` 以獨立 `_persist_lock` 於 `_cond` 鎖外持久化 `periodic_state.json` 與 `has_long_period_task`；`WorkspaceDaemon` 長週期 Idle TTL 豁免（解除豁免時刷 `record_external_activity()` 防瞬間停機）與 `recent_background_errors`（maxlen=16） |
| `core_v2/yscb.py` | Modify | `_deploy_core_from_provider` 新增 Windows 鎖檔原地逐檔原子同步與異常回滾 |
| `core_v2/sub_module_design/execution/{runtime,daemon}.md` | Modify | 1:1 同步更新公開簽名與不變量契約 |
| `core_v2/tests/{test_runtime_daemon,test_surface_cli_e2e,test_foundation_fs}.py` | Modify | 新增 C-1（Tier 0/1 與冷探測 SDK 匯入、PEP 563 DTO `DataclassCodec`、DAG/純契約/循環攔截、宿主 `yscb` 零污染、反向 DAG 重載連動）、C-2（鎖檔原地同步與回滾、`MOD_*` 校驗）、C-3（重啟持久化、長週期 TTL 豁免與解除續期、背景錯誤環形檢視與跨倉遮蔽）永久回歸測試 |
| `plans/roadmap/TODO.md`、`core_v2/{handoff,ROADMAP}.md`、`CHANGELOG.md` | Modify | 結案 `TODO-36`、`TODO-37`（P07 更新全域日誌與交接快照） |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `yscb.<mod>.sdk` 模組物件以內部唯一名 `_yscb_v2_sdk_<ws_hash>_<mod_pkg>_<gen>`（子模組加後綴）註冊於 `sys.modules`，使 `DataclassCodec` 可透過 `sys.modules.get(cls.__module__)` 正常解析 PEP 563 `from __future__ import annotations` 與 `ForwardRef`；全程絕不觸碰 `sys.modules["yscb"]`，對空 `fromlist` 回傳單次授權殼物件（僅含當前授權 `<mod>` 屬性，且嚴守 `Gate 0` 反射白名單不用裸 `setattr`/`getattr`），並於失效重載時清除 `sys.modules` 與呼叫 `DataclassCodec.evict_module_prefix`。
- **[P02:DR-02]** `DaemonStatusSnapshot.recent_background_errors` 採脫敏 `tuple[JsonObject, ...] = ()`（與同層 `profiler_summary: JsonObject` 一致），透過獨立 `deque(maxlen=16)` 記錄，確保 `daemon status` 可重複查詢且不消耗 `drain_background_errors()`，並於非 core／跨倉調用時遮蔽為空。
- **[P02:DR-03]** `PeriodicTriggerLoop` 磁碟寫入 `periodic_state.json` 採獨立 `_persist_lock` 於 `_cond` 鎖外執行以防阻塞排程鎖；當長週期任務由啟用轉停用而解除 Idle TTL 豁免時，主動呼叫 `IdleTtlMonitor.record_external_activity()` 重置閒置計時防瞬間停機。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core/execution/runtime/contracts.py
@dataclass(frozen=True, slots=True)
class ModuleDescriptor:
    module_id: ModuleId
    module_dir: HostPath
    entry_file: str = "module_entry.py"
    venv_group: Optional[str] = None
    venv_python: Optional[HostPath] = None
    eager_warmup: bool = False
    declared_tasks: tuple[TaskRouteSpec, ...] = ()
    direct_dependencies: tuple[ModuleId, ...] = ()

# core/execution/runtime/wire.py
@dataclass(frozen=True, slots=True)
class ModuleSdkCatalogEntry:
    module_id: ModuleId
    module_dir: HostPath
    direct_dependencies: tuple[ModuleId, ...] = ()

# WorkerBootstrapConfig 新增選填欄位:
#   sdk_catalog: tuple[ModuleSdkCatalogEntry, ...] = ()

# core/execution/runtime/module_slot.py (ProtectedModuleLoader 擴充)
class ProtectedModuleLoader:
    @classmethod
    def register_sdk_catalog(cls, workspace_key: str, entries: Sequence[ModuleSdkCatalogEntry]) -> None: ...
    @classmethod
    def invalidate_module_sdk(cls, workspace_key: str, module_id: Optional[ModuleId] = None) -> None: ...

# core/execution/daemon/service.py
@dataclass(frozen=True, slots=True)
class DaemonStatusSnapshot:
    # 既有欄位維持不變，末尾新增選填向下相容欄位:
    recent_background_errors: tuple[JsonObject, ...] = ()

class PeriodicTriggerLoop:
    def __init__(
        self, *, dispatcher: RuntimeDispatcher, config_view: Optional[ConfigViewPort],
        can_run_background: Callable[[], bool], execute_periodic_task: Callable[[TaskId], None],
        can_run_task: Optional[Callable[[TaskId], bool]] = None, on_error: Optional[Callable[[ErrorDetail], None]] = None,
        state_path: Optional[HostPath] = None,
    ) -> None: ...
    def has_long_period_task(self, idle_ttl_sec: float) -> bool: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：未宣告直接依賴、循環引用、或 `sdk` 內匯入非純契約模組一律拋 `ImportError`；`periodic_state.json` I/O 或解析異常 fail-open 忽略不中斷排程；`yscb.py` 原地同步遇 Symlink 拋 `_BootstrapSecurityError`，寫入失敗回滾後原樣拋出 `OSError`。
- **階段決策紀錄**：`[P03:DR-01]` `register_sdk_catalog` 與 `invalidate_module_sdk` 以 `workspace_key`（正規化 `workspace_root`）做多工作區隔離，避免同進程多個 `RuntimeDispatcher`（測試或跨工作區）互相覆蓋不同目錄的 `yscb.<mod>.sdk` 定義。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-04 與 `[P00:DR-01]` ~ `[P00:DR-04]` 100% 覆蓋。
- [x] **邊界防護**：EC-01 ~ EC-05 涵蓋宿主 `yscb` 隔離、純契約／循環攔截、重載反向失效、鎖檔回滾與時鐘回撥。
- [x] **依賴純淨**：嚴守 6 域單向 DAG 與 53+38 SDK 鎖定，零新增第三方依賴。
- **靈魂拷問與防護解法**：
  1. *同進程存在兩個工作區各自裝有不同版本 `ast/sdk.py` 時，`yscb.ast.sdk` 會不會互相汙染？* -> 依 `[P03:DR-01]` 將 SDK 快取鍵定為 `(workspace_key, sdk_fullname)`，並由呼叫幀歸屬的 `unique_pkg` 反查其所屬 `workspace_key`，100% 物理隔離跨工作區 SDK 版本！
  2. *Tier 0 模組使用 `InMemoryModule` 測試或從磁碟載入時，若模組目錄根本沒有 `sdk.py` 會不會影響既有流程？* -> 僅在呼叫端顯式執行 `import yscb.<mod>.sdk` 時按需解析並驗證檔案存在，無 `sdk.py` 之模組零額外 I/O 與零破壞性。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格 (Meso)** | `core_v2/sub_module_design/execution/{runtime,daemon}.md` | Modify | 1:1 同步 `ModuleDescriptor`、`ModuleSdkCatalogEntry`、`WorkerBootstrapConfig`、`ProtectedModuleLoader`、`PeriodicTriggerLoop`、`DaemonStatusSnapshot` |
| **交接與路線圖** | `core_v2/{handoff,ROADMAP}.md`、`plans/roadmap/TODO.md` | Modify | 結案 `TODO-36`、`TODO-37`（移出 Active TODOs）並刷新 LOC 與完成摘要 |
| **1.x 知識庫** | `docs/<Category>/*.md` | N/A | 嚴守潔淨室排除邊界 |
| **微觀註解** | 受異動 `core_v2/source/core/core/**/*.py` 與 `core_v2/yscb.py` | Modify | 齊備公開 API Docstring 與 Why-Driven 註解 |
| **發布日誌** | `CHANGELOG.md` | Modify | 於 P07 結案時追加本計畫發布摘要 |

- **決策定稿**：**[P04:DR-01]** 立即派發盲眼 `Pre-Code Analyze Gate` 審核本規格與憲法紅線，通過後依 `TASK-01`（C-1）→ `TASK-02`（C-2）→ `TASK-03`（C-3）→ `TASK-04`（測試）→ `TASK-DOC`（活規格與 TODO）推進。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01（C-1 模組公開 SDK 單向純淨拓樸引用）**：擴充 `contracts.py`、`wire.py`、`module_slot.py`、`route_index.py`、`turn_session.py`、`worker_pool.py`、`worker_entry.py`、`dispatcher.py` 與 `factory.py`，落地 `yscb.<mod>.sdk` 隔離載入、直接依賴 DAG 門禁、純契約守門、Tier 0/1 與冷探測透傳及重載反向失效
- [x] **TASK-02（C-2 `yscb.py` 鎖檔原地同步與 `contracts.py` 對齊）**：於 `core_v2/yscb.py` 補齊鎖檔逐檔原地原子覆寫與異常回滾，並對齊 `contracts.py` `venv_group.lower().startswith("mod_")`
- [x] **TASK-03（C-3 `@periodic` 持久化、長週期 Idle TTL 豁免與背景錯誤明細）**：於 `daemon/service.py` 與 `surface/bootstrap/system_module.py` 實作 `periodic_state.json` 持久化、長週期 TTL 豁免與 `DaemonStatusSnapshot.recent_background_errors`
- [x] **TASK-04（永久自動化回歸測試與雙模全量驗證）**：於 `test_runtime_daemon.py`、`test_surface_cli_e2e.py` 補齊 C-1 / C-2 / C-3 正負向與跨進程回歸測試，並通過 Linux `-B`/`-O -B` 全 9 大套件驗證
- [x] **TASK-DOC（活規格 1:1 對齊與 `TODO-36`/`TODO-37` 結案規劃）**：已完成 `execution/{runtime,daemon}.md` 1:1 同步並通過 Gate 0；`plans/roadmap/TODO.md` 因受唯讀鎖保護，已列為 `P06_test_plan.md` `UX-02` 授權項目

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-04 | Minor | `ModuleDescriptor.venv_group` 大小寫回歸測試併入 `test_runtime_daemon.py`（與 `runtime/contracts.py` 測試同置），未額外異動 `test_foundation_fs.py` | 已覆蓋 `MOD_AST`/`mod_ast`/`bad_group`，於 `runtime_daemon` 雙模全綠 |
| TASK-DOC | Minor | `plans/roadmap/TODO.md` 受 `agents-workflow/readonly`（`0o444`）保護，禁止未授權解鎖 | 嚴守 `[GATED]` 規範不繞過鎖檔，改列於 `P06_test_plan.md` `UX-02` 請開發者授權解鎖或於 P07 同步結案 `TODO-36`/`TODO-37` |
