# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 下游對接前置修復（背景脫鉤事件訂閱與 `core.env.list` 語意 URI 輸出）  
> 建立日期：2026-12-12  
> 所屬主計畫：獨立計畫（承接 Core 2.0 Wave 1.2 封版基線）  
> 狀態：Completed  
> 模型：Gemini 4 Neon (High)  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 訂閱端背景脫鉤契約全鏈路透傳 (`background_only`) | 於 `BoundEventSubscription`、`EventSubscriptionSpec`、`SubscriptionRouteSpec`、`@on_event(..., background_only=False)`、`CliSubscriptionSpec`（`tasks.index.json`）、`surface/sdk/client.py:_parse_subscription_specs` 與 `tests/_boot.py` 全面支援 `background_only: bool = False` 屬性；預設為 `False` 維持 100% 向下相容，並於編譯與反序列化強制 `require_pure_bool` 校驗（舊版缺鍵預設 `False`）。 | P0 | [P00:DR-01] |
| **FR-02** | Daemon 熱前景非同步轉背景 Turn 派發 | 於 Daemon 熱態前景 Turn（`TurnKind.HOT_FOREGROUND`，含 `COALESCE` StepFlight 排空與 `emit_imm`）命中 `background_only=True` 訂閱者時，不得於前景 Turn Steps 3~5 同步阻塞執行，改為封裝定向 `DeferredBackgroundSubscriberBatch`（含 `target_task_id`、`event_id`、`ordering`、`payloads`、`lineage`）交由 Daemon 背景排空通道轉入獨立 `TurnKind.HOT_BACKGROUND` Turn 非同步執行，前景請求立即返回；同事件之同步訂閱者（`background_only=False`）維持同步執行且絕不重複觸發。 | P0 | [P00:DR-01] |
| **FR-03** | 熱背景直行與冷模式確定性略過診斷 | 於 `TurnKind.HOT_BACKGROUND`（原已處於背景 Turn）命中 `background_only=True` 訂閱者時，直接於當前背景 Turn 內依既有管線執行不重複轉發；於冷模式（`TurnKind.COLD`，含 `--cold` 與無 Daemon 本地冷派發）先套用 `payload_filter`，命中 `background_only=True` 訂閱者時優先（早於 `DAEMON_ONLY` 靜默跳過）確定性略過不執行，並透過 `event_diagnostics` 記錄非致命 `ErrorDetail(ErrorCode.DAEMON_UNAVAILABLE, ...)`，不使主任務 `TaskOutcome.ok` 失敗。 | P0 | [P00:DR-01] |
| **FR-04** | `core.env.list` 同倉語意 URI 輸出 (`site_packages_uris`) | `CoreSystemModule.env_list` 保留既有對非 `core` 業務模組與跨倉呼叫之實體路徑遮罩（`env_dir=None`、`site_packages_dirs=[]`），並新增 `site_packages_uris: list[str]`（標準 `yscb.venv://<dirname>/...` 語意 URI，去重排序且通過無符號連結與邊界 containment 校驗）；同工作區呼叫（含 `core`、CLI 與業務模組如 `vscode-support`）皆可見，跨工作區呼叫（`is_active_cross_workspace_call()`）嚴格遮蔽為 `[]`。 | P0 | [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 非純布林 `background_only`（如 `1`、`"true"`、`None`）傳入 `@on_event`、`EventSubscriptionSpec`、`SubscriptionRouteSpec`、`CliSubscriptionSpec` 或 `tasks.index.json` | 立即拋出 `ValueError`（經 `require_pure_bool` 嚴格攔截，不靜默強轉）。 |
| **EC-02** | 跨前景 $\to$ 脫鉤背景 Turn 構成事件因果循環（如前景 `A` 發 `ev1` $\to$ `background_only` 訂閱者再發 `ev1` 回環） | 脫鉤批次完整攜帶來源 `sub_lineage: CausalLineage` 進入背景 Turn；背景訂閱者發射衝突事件時仍立即觸發 `EventCycleError`（`ErrorCode.EVENT_CYCLE_DETECTED`）並記入背景錯誤診斷。 |
| **EC-03** | 脫鉤佇列高頻湧入同 `(target_task_id, event_id)` 事件，或遭遇 Daemon `QUIESCE` / `DRAINING` / `STOPPED` | `UNORDERED` 批次依 `(target_task_id, event_id)` 自動合併 `payloads` 與 `CausalLineage.merge(...)` 防止記憶體膨脹；`ORDERED` 維持嚴格 FIFO；`QUIESCE` 期間安全等待恢復不遺失；`DRAINING` / `STOPPED` 時拒絕收單並由前景記入 `DAEMON_UNAVAILABLE` 診斷，停機前由 `_active_bg_turns` 確保在途背景執行緒全數收斂（0 孤兒執行緒、0 `ResourceWarning`）。 |
| **EC-04** | `RuntimeDispatcher(is_daemon_host=True)` 獨立運行（未掛載 `WorkspaceDaemon` 外殼之單元測試場景）收到 `background_only=True` 脫鉤請求 | 若未綁定外部 Daemon 排程器，`RuntimeDispatcher` 透過內建受容器追蹤之背景排空工作緒執行（於 `shutdown()` 排空收斂），確保獨立 `is_daemon_host=True` 測試行為與完整 Daemon 一致且零資源洩漏。 |
| **EC-05** | `emit_imm(..., strict=True)` 觸發 `background_only=True` 訂閱者 | 熱前景中交由背景脫鉤排隊立即返回不阻塞 `emit_imm`；冷模式中確定性略過並記錄非致命診斷，不因 `strict=True` 中斷前景主任務；熱背景中正常同步執行並套用 `strict=True` 失敗傳播。 |
| **EC-06** | `core.env.list` 面對跨工作區呼叫、非法/符號連結 `site-packages` 目錄或無 `.venv` 環境 | 跨工作區呼叫必回傳 `env_dir=None`、`site_packages_dirs=[]`、`site_packages_uris=[]`；任何符號連結或越出 `env_dir` 之 `site-packages` 均遭略過且不得出現在 `site_packages_uris`；無環境時回傳空清單不報錯。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 領域 DAG 與零反向依賴 | 嚴守六大功能域單向匯入白名單（`execution.runtime` 0 行匯入 `execution.daemon`），100% 通過 `test_gate0.py`（0 `Any`、0 `# type: ignore`、0 `SyntaxWarning`）與 `test_unplug.py` 15 階段物理拔除測試。 |
| **NFR-02** | SDK 門面與既有契約守恆 | `core.surface.sdk.__all__`（53 符號）與 `core.surface.sdk.advanced.__all__`（38 符號）精確不變；既有 1.x `ys_codebase/source/**`、`docs/**` 與 `.vscode/settings.json` 零異動；全 9 大驗證套件於 `-B` 與 `-O -B` 雙模 100% 通過且 `0 ResourceWarning`。 |
| **NFR-03** | 前景延遲隔離與鎖序安全 | 含慢速 `background_only=True` 訂閱者（如模擬 300ms+ 耗時）時，熱前景請求返回耗時與該背景訂閱者執行時間完全解耦（不等待背景完成）；新增背景佇列鎖絕不與 `reload_gate` / `installer.lock` 形成鎖序反轉。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]` 既有實體路徑遮罩守門（`test_surface_cli_e2e.py:8012-8040`）**：`core.env.list` 對非 `core` 業務模組刻意遮蔽 `env_dir` 與 `site_packages_dirs`，本次透過新增語意欄位 `site_packages_uris` 解鎖同倉模組消費需求，嚴禁放寬既有實體路徑遮罩。
- **`[!NOTE]` 三處 `tasks.index.json` 訂閱解析點**：`surface/cli/index.py`（`CliSubscriptionSpec`）、`surface/sdk/client.py`（`_parse_subscription_specs`）與 `tests/_boot.py`（`_parse_task_route`）皆獨立解析 `subscriptions`，必須同步補齊 `background_only`。
- **`[!NOTE]` `Gate 0` 1:1 活規格同步**：任何新增公開類別、欄位或方法簽名皆須 1:1 同步至對應 `core_v2/sub_module_design/**/*.md`，否則 `test_gate0.py` 將直接攔截。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[1. 背景脫鉤事件訂閱管線 (Zero Reverse Import: runtime <- callback <- daemon)]
@on_event(EV, background_only=True)
  └─> EventSubscriptionSpec.background_only -> SubscriptionRouteSpec.background_only
        ├─> tasks.index.json (CliSubscriptionSpec) <-> surface/sdk/client.py
        └─> RuntimeDispatcher.run_event_step / _dispatch_immediate_event:
              ├─ TurnKind.COLD           -> skip + record non-fatal ErrorDetail(DAEMON_UNAVAILABLE)
              ├─ TurnKind.HOT_BACKGROUND -> execute inline in current background Turn
              └─ TurnKind.HOT_FOREGROUND -> enqueue DeferredBackgroundSubscriberBatch
                   ├─ Daemon bound: WorkspaceDaemon._enqueue_deferred_bg_event()
                   │     └─ _active_bg_turns + UNORDERED merge + QUIESCE wait + single-flight drain thread
                   │          └─ RuntimeDispatcher.run_deferred_background_subscriber(batch)
                   │               └─ TurnKind.HOT_BACKGROUND TurnScope (with sub_lineage) -> execute subscriber + drain downstream events
                   └─ Standalone is_daemon_host=True: RuntimeDispatcher internal background queue (drained on shutdown())

[2. core.env.list 語意 URI 輸出]
CoreSystemModule.env_list(ctx)
  ├─ expose_physical = not cross_ws and (caller_mod is None or caller_mod == CORE_MODULE_ID)
  ├─ expose_uris     = not cross_ws
  └─ 輸出 env_dir / site_packages_dirs (受 expose_physical 控制) + site_packages_uris (受 expose_uris 控制)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/execution/event/engine.py` | Modify | `BoundEventSubscription` 新增 `background_only` 屬性；`EventSubscriptionSpec` 新增 `background_only: bool = False` 與 `require_pure_bool` 驗證。 |
| `core_v2/source/core/core/execution/runtime/contracts.py` | Modify | `SubscriptionRouteSpec` 新增 `background_only: bool = False`；新增 `DeferredBackgroundSubscriberBatch`（含唯讀 `is_unordered` 與 `merge_with(other)` 供 `daemon`/`dispatcher` 零重複複用）與 `DeferredBackgroundEventScheduler` 類型別名；更新 `_validate_bound_subscription_item` 與 `TaskMetadata.to_route_spec`。 |
| `core_v2/source/core/core/execution/runtime/module_slot.py` | Modify | 將控制面符號 `DeferredBackgroundSubscriberBatch` 與 `DeferredBackgroundEventScheduler` 納入 `_FORBIDDEN_BUSINESS_RUNTIME_ATTRS`，封鎖沙盒業務模組直接匯入。 |
| `core_v2/source/core/core/execution/runtime/__init__.py` | Modify | 匯出 `DeferredBackgroundSubscriberBatch` 與 `DeferredBackgroundEventScheduler`。 |
| `core_v2/source/core/core/execution/runtime/dispatcher.py` | Modify | 新增 `bind_daemon_background_event_scheduler` 與 `run_deferred_background_subscriber`（含獨立 `is_daemon_host` 內建背景佇列與 `shutdown()` 排空）；`run_event_step` 與 `_dispatch_immediate_event` 先跑 `payload_filter`，冷模式下優先處理 `background_only` 診斷（先於 `DAEMON_ONLY` 靜默跳過），熱前景走脫鉤排程、熱背景直行。 |
| `core_v2/source/core/core/execution/daemon/service.py` | Modify | `WorkspaceDaemon` 僅於持有 `daemon.lock` 之 `run_forever` 綁定 `_enqueue_deferred_bg_event` 並於 `_execute_full_shutdown` 解綁為 `None`；新增 `_deferred_ev_queue`（透過 `batch.is_unordered` / `batch.merge_with()` 零匯入 `event` 完成折疊）、單飛背景排空執行緒（整合 `_active_bg_turns`、`QUIESCE` 等待、`DRAINING` 拒收與 `_record_bg_diags`）。 |
| `core_v2/source/core/core/surface/sdk/declarative.py` | Modify | `@on_event` 與 `_EventDeclSpec` 新增 `background_only: bool = False` 並透傳至 `EventSubscriptionSpec`。 |
| `core_v2/source/core/core/surface/sdk/client.py` | Modify | `_parse_subscription_specs` 解析 `background_only`（預設 `False`）並嚴格驗證純布林。 |
| `core_v2/source/core/core/surface/cli/index.py` | Modify | `CliSubscriptionSpec` 新增 `background_only: bool = False`，同步更新 `to_json_dict`、`from_json_dict`、`to_route_spec` 與 `compile_tasks_index`。 |
| `core_v2/source/core/core/surface/bootstrap/system_module.py` | Modify | `CoreSystemModule.env_list` 產出並依 `not cross_ws` 輸出 `site_packages_uris`（保留 `env_dir` / `site_packages_dirs` 遮罩不變）。 |
| `core_v2/sub_module_design/{execution/{event,runtime,daemon},surface/{sdk,cli,composition_and_bootstrap}}.md` | Modify | 1:1 同步 6 份 Active Living Specs 公開簽名與行為契約。 |
| `core_v2/tests/{_boot,test_runtime_daemon,test_surface_sdk,test_surface_cli_e2e}.py` | Modify | `_boot.py` 補齊 `background_only` 解析；歸戶新增 FT/ET/RT 契約、Daemon 脫鉤與 `env_list` 語意 URI 測試。 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01] 定向訂閱者批次（`DeferredBackgroundSubscriberBatch`）取代整顆事件重發**：同一個 `EventId` 可能同時掛載同步與 `background_only` 訂閱者；定向封裝 `(target_task_id, event_id, ordering, payloads, lineage)` 確保同步訂閱者僅在前景執行一次，而背景訂閱者在獨立 `HOT_BACKGROUND` Turn 執行且完整延續 `CausalLineage` 防環路與衍生下游事件排空。
- **[P02:DR-02] 反向依賴隔離與持鎖生命週期綁定（Control-Plane Callback Port）**：維持 `execution.runtime` 0 行匯入 `execution.daemon` 且 `execution.daemon` 0 行匯入 `execution.event`；`WorkspaceDaemon` 僅於 `run_forever` 取得獨佔 `daemon.lock` 後呼叫受 `assert_kernel_or_host_control_caller` 保護的 `dispatcher.bind_daemon_background_event_scheduler(...)` 綁定排程回呼，並於 `_execute_full_shutdown` `finally` 解綁為 `None`（杜絕競爭實例劫持與強參考環）；未掛載 Daemon 外殼之獨立 `is_daemon_host=True` 實例則由 `RuntimeDispatcher` 內建有界背景執行緒兜底並於 `shutdown()` 排空。
- **[P02:DR-03] 內聚 `DeferredBackgroundSubscriberBatch` 折疊、`QUIESCE` 無損等待與冷模式優先序**：將 `is_unordered` 屬性與 `merge_with(other)` 折疊方法內聚於 `DeferredBackgroundSubscriberBatch`（`runtime/contracts.py`），供 `WorkspaceDaemon._deferred_ev_queue` 與 `RuntimeDispatcher` 獨立背景佇列共用且維持 `daemon` 零匯入 `event`；遭遇全域或目標模組 `QUIESCE` 時於 `_cond` 等待恢復後繼續執行，停機時安全收斂退出；冷模式下先檢驗 `payload_filter`，命中後優先走 `background_only` 診斷分支（早於 `DAEMON_ONLY` 靜默跳過），避免 `DAEMON_ONLY` + `background_only=True` 訂閱者被無聲吞沒。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core/execution/event/engine.py
class BoundEventSubscription(Protocol, Generic[TIn_co]):
    @property
    def event_id(self) -> EventId: ...
    @property
    def payload_filter(self) -> Optional[Mapping[str, tuple[JsonPrimitive, ...]]]: ...
    @property
    def background_only(self) -> bool: ...
    def decode_and_map(self, raw_payloads: Sequence[JsonObject]) -> Optional[TIn_co]: ...

@dataclass(frozen=True, slots=True)
class EventSubscriptionSpec(Generic[TPayload, TIn]):
    event: EventMetadata[TPayload] | EventId
    batch_mapper: Callable[[Sequence[TPayload]], Optional[TIn]]
    payload_filter: Optional[Mapping[str, tuple[JsonPrimitive, ...]]] = None
    payload_type: Optional[type[TPayload]] = None
    background_only: bool = False

# core/execution/runtime/contracts.py
@dataclass(frozen=True, slots=True)
class SubscriptionRouteSpec:
    event_id: EventId
    payload_filter: Optional[Mapping[str, tuple[JsonPrimitive, ...]]] = None
    background_only: bool = False

@dataclass(frozen=True, slots=True)
class DeferredBackgroundSubscriberBatch:
    target_task_id: TaskId
    event_id: EventId
    ordering: EventOrdering
    payloads: tuple[JsonObject, ...]
    lineage: CausalLineage = field(default_factory=CausalLineage)
    @property
    def is_unordered(self) -> bool: ...
    def merge_with(self, other: DeferredBackgroundSubscriberBatch) -> DeferredBackgroundSubscriberBatch: ...

DeferredBackgroundEventScheduler: TypeAlias = Callable[[DeferredBackgroundSubscriberBatch], bool]

# core/execution/runtime/dispatcher.py (RuntimeDispatcher)
def bind_daemon_background_event_scheduler(
    self,
    scheduler: Optional[DeferredBackgroundEventScheduler],
) -> None: ...

def run_deferred_background_subscriber(
    self,
    batch: DeferredBackgroundSubscriberBatch,
) -> TurnExecutionReport: ...

# core/surface/sdk/declarative.py
def on_event(
    event: EventMetadata[TPayload] | EventId | str,
    *,
    payload_filter: Optional[Mapping[str, Sequence[JsonPrimitive]]] = None,
    mapper: Optional[Callable[[Sequence[TPayload]], Optional[TIn]]] = None,
    background_only: bool = False,
) -> Callable[[_TFn], _TFn]: ...

# core/surface/cli/index.py
@dataclass(frozen=True, slots=True)
class CliSubscriptionSpec:
    event_id: EventId
    payload_filter: Optional[Mapping[str, tuple[JsonPrimitive, ...]]] = None
    background_only: bool = False
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - `background_only` 傳入非純 `bool`（含 `int`、`str`、`None`）於所有契約建構子、`@on_event`、`CliSubscriptionSpec.from_json_dict` 與 `_parse_subscription_specs` 一律拋出 `ValueError`。
  - `bind_daemon_background_event_scheduler` 與 `run_deferred_background_subscriber` 受 `assert_kernel_or_host_control_caller` 守門，非控制面業務模組直接呼叫一律拋出 `YscbError(ErrorCode.ACCESS_DENIED)`。
  - 冷模式略過 `background_only=True` 訂閱者或熱模式 Daemon 已進入 `DRAINING`/`STOPPED` 無法收單時，於 `event_diagnostics` 寫入非致命 `ErrorDetail(ErrorCode.DAEMON_UNAVAILABLE, ..., source_task=str(task_id))`，不覆蓋主任務 `TaskOutcome.ok`。
  - `core.env.list` 回傳項目維持 `env_dir`、`metadata`、`active`、`bound_modules`、`site_packages_dirs`，並新增 `site_packages_uris: list[str]`（跨工作區呼叫恆為 `[]`）。
- **階段決策紀錄**：`[P03:DR-01]` 不將 `DeferredBackgroundSubscriberBatch` / `DeferredBackgroundEventScheduler` 暴露至 `core.surface.sdk` 或 `core.surface.sdk.advanced`，維持 53+38 雙層 SDK 符號集合完全不變；下游模組僅透過 `@on_event(..., background_only=True)` 消費該能力。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：`FR-01` ~ `FR-04` 皆已於介面簽名與實作清單中完整對齊
- [x] **邊界防護**：`EC-01` ~ `EC-06` 皆有具體錯誤攔截、合併與停機收斂策略
- [x] **依賴純淨**：100% 符合 `NFR-01` ~ `NFR-03` 指標約束
- **靈魂拷問與防護解法**：
  1. **若 `background_only` 背景訂閱者本身在背景 Turn 內又發射了衍生事件（例如 `kdb` 發出索引完成事件）如何處理？** `run_deferred_background_subscriber` 建立完整 `TurnScope(kind=TurnKind.HOT_BACKGROUND)`，執行完目標訂閱者後將其 `committed_events` 交由 `TurnEngine.execute_event_turn` 正常排空（且保留完整 `sub_lineage` 持續偵測跨 Turn 環路）。
  2. **若 Daemon 於 `QUIESCE` 期間收到前景 `core.*` 豁免任務觸發 `background_only` 訂閱者，或背景排空遇 `QUIESCE` 會不會死鎖？** `WorkspaceDaemon._drain_deferred_bg_events_worker` 僅在持 `_cond` 狀態檢查且未持任何外部鎖時等待 `reload_gate` 解鎖（透過已註冊之 `_wake_cond` 喚醒），且 `stopping`/`stopped` 條件可即時打斷等待，絕不阻塞 `CONTROL_QUIESCE` 或 `shutdown()`。
  3. **`core.env.list` 之 `site_packages_uris` 會否破壞既有 `test_surface_cli_e2e.py` 安全斷言？** 不會；既有斷言僅驗證非 `core` 呼叫時 `env_dir is None and site_packages_dirs == []`，此二者遮罩條件維持 100% 不變，新增欄位 `site_packages_uris` 僅提供同倉 `yscb.venv://` 語意 URI 且對跨倉仍強制遮為 `[]`。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格 (Domain 5)** | `core_v2/sub_module_design/execution/{event,runtime,daemon}.md` | Modify | 1:1 同步 `background_only`、`DeferredBackgroundSubscriberBatch`、`bind_daemon_background_event_scheduler`、`run_deferred_background_subscriber` 與 Daemon 脫鉤排空機制 |
| **活規格 (Domain 6)** | `core_v2/sub_module_design/surface/{sdk,cli,composition_and_bootstrap}.md` | Modify | 1:1 同步 `@on_event(..., background_only=...)`、`CliSubscriptionSpec.background_only` 與 `core.env.list` `site_packages_uris` 契約 |
| **微觀註解** | 受影響 Core 2.0 源碼 Docstrings | Modify | 同步更新介面與方法 Docstring（零 `FR/EC/DR` 工單編號） |
| **1.x 知識庫 (`docs/`)** | `docs/**` | N/A | 本計畫嚴格隔離於 `./core_v2/` 潔淨室，不觸碰 1.x `docs/` |
| **發布日誌** | `CHANGELOG.md` | Modify | 僅於 Phase 7 結案時追加本次摘要（P01~P06 不提前修改） |

- **決策定稿**：**[P04:DR-01]** 全面依上述契約動工，實作完成後於標準 `-B` 與最佳化 `-O -B` 雙模執行 Core 2.0 全套 9 大驗證套件（含 `Gate 0` 與 `test_unplug`）達成 100% 全綠。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：擴充 `execution/event/engine.py`、`execution/runtime/{contracts,module_slot,__init__}.py`、`surface/sdk/{declarative,client}.py`、`surface/cli/index.py` 與 `tests/_boot.py` 全鏈路 `background_only: bool = False` 契約、折疊方法、控制面匯入守門與序列化校驗
- [x] **TASK-02**：實作 `execution/runtime/dispatcher.py` 與 `execution/daemon/service.py` 之 `background_only` 三態分流、定向背景脫鉤批次、Daemon 佇列折疊／`QUIESCE` 等待／`DRAINING` 停機收斂與冷模式非致命診斷
- [x] **TASK-03**：更新 `surface/bootstrap/system_module.py` `CoreSystemModule.env_list` 新增同倉可見、跨倉遮蔽之 `site_packages_uris`（保留實體路徑遮罩不變）
- [x] **TASK-04**：1:1 同步 6 份 Active Living Specs（`event.md`、`runtime.md`、`daemon.md`、`sdk.md`、`cli.md`、`composition_and_bootstrap.md`）與相關 Docstrings
- [x] **TASK-05**：於 `core_v2/tests/{test_runtime_daemon,test_surface_sdk,test_surface_cli_e2e}.py` 補齊 `FT`/`ET`/`RT` 測試（含熱前景非阻塞實測、跨 Turn 因果環路、冷模式診斷、`emit_imm`、`QUIESCE`/`DRAINING`、同倉與跨倉 `core.env.list` 驗證）並跑過受影響套件 `-B` / `-O -B` 驗證

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-05 | Minor | Windows 11 上完整 `surface_cli_e2e` 單趟耗時約 16 分鐘，故於 `-B` 跑過完整 `gate0`/`surface_sdk`/`runtime_daemon`/`surface_cli_e2e`，於 `-O -B` 跑過 `gate0`/`unplug`/`surface_sdk` 及 `runtime_daemon` 新增測試與 `quiesce` 獨立驗證；另依開發者顯式指示跳過 Pre-UX 盲審並將 P06 人工驗收標定為 `[跳過/免測]` 直接結案。 | 如實記錄於 `P06_test_plan.md` 與 `P07_walkthrough.md` |
