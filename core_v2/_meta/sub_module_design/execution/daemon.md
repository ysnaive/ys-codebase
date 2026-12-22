# 子模組架構設計規格：`core.execution.daemon`（每專案常駐守護外殼、單一條件監督迴圈與四大背景觸發器）

> **所屬功能域**：`Domain 5 — 執行與常駐調度域 (execution/)`
> **模組路徑**：`core_v2/source/core/core/execution/daemon/`（`service.py`、`spawn_probe.py`、`__init__.py`）
> **依賴上限（Allowed Imports）**：`foundation/*`、`filesystem.fs`、`execution.{runtime, lifecycle, rpc}`
> **禁止反向依賴（Forbidden Imports）**：`execution.event`、`metadata/*`、`packaging/*`、`surface/*`
> **狀態**：`Active Living Spec — Clean-Sheet Simplified & Orthogonal Benchmark Aligned`

## 1. 模組定位與極簡外殼邊界 (Positioning & Thin-Shell Principle)

所有派發決策、`resource_key` 鎖與 `Tier1WorkerPool` 均已收斂至 `execution.runtime`；**`core.execution.daemon` 專職扮演「每專案獨立常駐進程外殼 + 單一條件監督迴圈 + 背景信號觸發器」**（且 `DaemonRunState = ContainerState` 直接複用 `lifecycle.ContainerState`，零重複狀態列舉）：
1. **零分流邏輯**：收到外部 RPC 業務請求或內部監視/定時觸發，**100% 委派同一個 `RuntimeDispatcher` 執行**。
2. **事件驅動單一監督迴圈（Single Supervisor Loop + `_DirtyPathsAccumulator`）**：所有檔案監視回呼於 `daemon.json` 發布前即建立初始目錄快照基線（確保 `WARMING` 預熱期間之組態或模組異動零漏接），並僅以 $O(1)$ 非阻塞寫入內部 `_DirtyPathsAccumulator` 喚醒單一條件變數 `_cond`；執行重載或全域靜默恢復時，於共享 `installer.lock` 內**先完成監視器快照重同步與髒佇列清理，再讀取磁碟重載模組/組態**，確保重載預熱期間新發生的第二次檔案修改絕不被覆蓋漏接。

## 2. 核心架構與競態防禦機制 (Core & Race-Free Mechanisms)

### 2.1 單實例權威鎖、`spawn.lock` 防啟動風暴與 `daemon.json` 寫入獨佔權

1. **雙鎖職責分離（根除啟動風暴與搶鎖早退）**：
   - **`.cache/daemon/daemon.lock`（Daemon 存活獨佔鎖）**：僅由常駐 Daemon 進程自身於啟動首步非阻塞獨佔持有防殭屍排隊（外部客戶端**嚴禁以獨佔模式試探此鎖**）。
   - **`.cache/daemon/spawn.lock`（背景拉起單飛鎖）與 `.cache/daemon/spawn_probe.json`（實證背景回收探針）**：外部多個 CLI / SDK 進程同時觸發 `auto_spawn` 時，`SingleFlightDaemonSpawner` 以非阻塞競爭 `spawn.lock`、核驗 `spawn_lease.json` 並經 `spawn_probe.json`（以 `hostname|platform` 分鍵、`REAP_THRESHOLD=2`）偵測遭沙盒靜默回收之環境——連續異常消失達門檻即阻斷自動拉起（`YSCB_FORCE_DAEMON=1` 可覆寫；任一次正常退出重置為 `0`），徹底消滅多進程拉起風暴與無效反覆拉起。
2. **`daemon.json` 寫入與刪除獨佔鐵律**：
   - **唯有已成功持有 `daemon.lock` 的 Daemon 進程自身**有權原子寫入（權限 `0o600`）或於停機釋放 `daemon.lock` 前刪除 `.cache/daemon/daemon.json`；顯式 `CONTROL_STOP` 或系統終止信號會執行排空停機並回報容器 `teardown_diagnostics`。

### 2.2 原子狀態鎖：根除 Idle TTL 停機瞬間競態與空閒長連線不卡休眠

1. **單一 `_cond` 原子互斥與鎖外 I/O**：Daemon 以條件變數 `_cond` 保護 `state`（`BOOTING / WARMING / READY / QUIESCED / DRAINING / STOPPED`）與在途計數器，並將 `stop_accepting()` 與 `installer.lock` 檔案鎖探測移出 `_cond` 臨界區外避免阻塞入站串流。
2. **無縫拒收降級與空閒長連線休眠保證**：
   - 入站請求於 `_cond` 內通過收單閘門後原子遞增 `_active_fg_calls`（或背景 `_active_bg_turns`）、預先登記 `reload_gate.enter_rpc_call` 防收單至派發間隙被靜默，刷新 `IdleTtlMonitor` 後送出 `CALL_ACCEPTED`；若進入停機中（`_stopping` / `_stopped`）或 `DRAINING / STOPPED`，收單閘門立即放行並**不送出 `CALL_ACCEPTED`** 直接回傳未收單拒收結果（客戶端拿到 `was_accepted=False`，100% 安全無感轉為本地冷跑或透明重連新 Daemon）。
   - `IdleTtlMonitor.is_expired()` 到期時，唯有當 `_active_fg_calls == 0`、`_active_bg_turns == 0` 且無待處理髒路徑時才原子切換為 `DRAINING`，隨後於鎖外呼叫 `RpcServerListener.stop_accepting()` 並於收尾階段刪除 `daemon.json` 與關閉空閒連線，保證**任何已收到 `CALL_ACCEPTED` 的請求絕不會被 Idle TTL 中途腰斬**。
3. **精確活動計時與長週期豁免**：僅外部前景業務 `CALL_START`（排除背景優先級與唯讀控制查詢 `CONTROL_STATUS / PING`）與非免回音之真實外部檔案/設定變動會刷新 `Idle TTL`；內部 `PeriodicTriggerLoop` 輪詢絕不續命。惟當存在至少一個已啟用且 `interval > idle_ttl_sec` 之長週期定時任務時，Daemon 自動豁免 Idle TTL 停機並於 `DaemonStatusSnapshot` 回傳 `idle_ttl_remaining_sec=None`（停用解除豁免時主動呼叫 `IdleTtlMonitor.record_external_activity()` 重置閒置基準防瞬間到期；短週期 `interval <= idle_ttl_sec` 維持既有到期契約）。

### 2.3 四大背景觸發源、單趟批次去重與 `core` 異動安全停機時序

1. **空間變更監視（`space_watch_roots`）與前景讓步**：於 `WARMING` 前先行啟動 `PollingDirectoryWatcher` 建立快照基線（預設輪詢間隔為 `1.0s`，並透過 `space_ignored_dir_names` 與嵌套 `yscb_root` 排除避免掃描內部工作目錄；當有活躍前景呼叫 `_active_fg_calls > 0` 時，監督迴圈讓步推遲重型髒批次處理並附 `5.0s` 防飢餓上限），並在首次進入 `READY` 時確保觸發唯一一次 `startup_catchup=True`。
2. **組態與模組單趟去重重載（`_process_dirty_batch`）與 30s 空閒 Worker 記憶體健康巡檢**：合併 `reload_modules` 與 `module_paths`，在共享 `installer.lock` 保護下先重同步監視器基線再單趟完成模組與組態重載；此外監督迴圈於 `READY` 且未靜默時每 `30s` 於 `_cond` 鎖外呼叫 `tier1_pool.sweep_idle_worker_memory()` 原子回收膨脹空閒 Worker 並寫入 `worker_memory_recycle` 飛行日誌（絕不呼叫 `record_external_activity()` 續命 Idle TTL）。
3. **`PeriodicTriggerLoop`（組態閘控 + `fixed-delay` + UTC 持久化基準定時觸發器）**：
   - 依 `TaskRouteSpec.periodic`（`PeriodicScheduleSpec`）運作：若綁定之 `enabled_config_key` 為 `False`，完全靜默待機零觸發；組態開啟或週期變更時動態啟停，並提供 `has_long_period_task(idle_ttl_sec)` 供 Daemon 判定長週期 Idle TTL 豁免。
   - 嚴格採用**「上一輪執行完畢後再起算間隔（`fixed-delay`）」**，杜絕慢任務造成背景排程重疊堆積；任務完成後於 `_cond` 鎖外持獨立 `_persist_lock` 透過無連結 `atomic_write_json` 將各 `TaskId` 完成 UTC epoch 原子落盤至 `.cache/daemon/periodic_state.json`（fail-open 忽略損毀／Symlink／I/O 異常；重啟未到期續等剩餘秒數、逾期即補跑一次、時鐘大幅回撥則捨棄該筆立即排程）。
4. **脫鉤背景事件訂閱排空（`background_only=True`）與模組熱重載／`core` 異動安全停機**：
   - **前景事件背景脫鉤佇列（`_deferred_ev_queue`）**：`WorkspaceDaemon` 於持有獨佔 `daemon.lock` 之 `run_forever` 透過 `dispatcher.bind_daemon_background_event_scheduler(...)` 綁定排程通道（並於 `_execute_full_shutdown` 解綁為 `None`）；當熱前景 Turn 命中宣告 `background_only=True` 之訂閱者時，定向批次 `DeferredBackgroundSubscriberBatch` 會立即入列並交由單飛背景執行緒（納入 `_active_bg_turns`、受 `QUIESCE`/`DRAINING`/Idle TTL 統一管理、`UNORDERED` 透過 `batch.merge_with(...)` 原地折疊、零匯入 `execution.event`）以獨立 `HOT_BACKGROUND` Turn 執行，前景請求立即返回而不被重型訂閱者阻塞。
   - **啟動期純記憶體核心檔案樹基線（`_boot_core_snapshot`）**：於 `__init__` 擷取記憶體載入時之 `.modules/core` 純記憶體內容 SHA-256 快照（`manifest.json` 先正規化預設欄位防回滾誤報），無需磁碟快取檔與 racy-clean 視窗即可偵測 `.modules/core` 實質變動。
   - **Flight Recorder 生命週期事件流（Stream 1 `daemon/`）與執行期效能摘要（`ProfilerRingBuffer`）**：統一使用 `daemon_boot_id` 記錄 `boot_start / ready / rpc_done / watcher_dirty / reload_start / reload_done / quiesce / core_restart / idle_ttl_stop / shutdown / crash`，並將最近執行軌跡收斂至 `DaemonStatusSnapshot.profiler_summary`。
   - **`core` 內核自身變動（安全停機退出 + 下次 `auto_spawn` 拉起新版）**：嚴格執行 **① 切換 `DRAINING` 停收新單並排空在途請求 $\rightarrow$ ② 關閉監聽埠、清除本身 `daemon.json` 並釋放 `daemon.lock` 後乾淨退出**；後續 CLI / SDK 呼叫自然經 `SingleFlightDaemonSpawner` (`auto_spawn`) 自動拉起新版 Daemon。

### 2.4 單一全域 `QUIESCE` 屏障、無阻塞恢復與崩潰自癒

1. **全域單一靜默屏障與單調 `epoch` 租約（Global Quiesce Barrier & Monotonic Lease）**：當外部冷安裝發送 `CONTROL_QUIESCE` 時，由 `LifecycleReloadGate` 單一全域狀態機排空在途非核心工作並以單調上界 `max` 統一追蹤租約期限與遞增 `quiesce_epoch`（短租約絕不縮短既有長租約）。`QUIESCED` 期間所有外部 `HYBRID` 請求安全排隊等待 `RESUME`（`core.*` 任務及已受理之重入鏈豁免），背景診斷統一收斂為扁平有界 `deque[ErrorDetail]`（經 `safe_exception_summary` 隔離異常字串），並同步維護獨立脫敏只讀環形緩衝（上限 16 筆）暴露於 `DaemonStatusSnapshot.recent_background_errors`（不消耗 `drain_background_errors()`）。
2. **可取消共享鎖恢復與租約到期自癒**：收到 `CONTROL_RESUME`（若 `installer.lock` 正被獨佔則標記延遲恢復交由單一監督迴圈排程，不丟失信號）或租約到期且確認 `.cache/locks/installer.lock` 已釋放時，以共享鎖安全完成全域 `dispatcher.execute_daemon_quiesce_resume()`（若偵測到 `.modules/core` 變動則自動安全停機退出），完成後回到 `READY` 並喚醒排隊請求。

## 3. 核心 OOP 類別與強型別契約規格 (`core/execution/daemon/`)

```python
from dataclasses import dataclass, field
from typing import Callable, Final, Optional, Sequence
from core.execution.lifecycle import ContainerState
from core.execution.rpc import FrameKind, InboundCallHandler
from core.execution.runtime import ConfigViewPort, DaemonSpawner, RuntimeDispatcher, VfsEchoGuardPort, WorkerProcessSnapshot
from core.foundation.observability import CancellationToken
from core.foundation.errors import ErrorDetail
from core.foundation.primitives import HostPath, JsonObject, ModuleId, TaskId
from core.foundation.profiler import FlightLogRouter

DaemonRunState = ContainerState


@dataclass(frozen=True, slots=True)
class DaemonStatusSnapshot:
    state: ContainerState
    pid: int
    boot_id: str
    port: int
    uptime_sec: float
    idle_ttl_remaining_sec: Optional[float]
    active_foreground_calls: int
    tasks_handled: int
    active_tier1_workers: tuple[WorkerProcessSnapshot, ...]
    degraded_modules: tuple[str, ...] = ()
    background_error_count: int = 0
    profiler_summary: JsonObject = field(default_factory=dict)
    recent_background_errors: tuple[JsonObject, ...] = ()
    in_flight_tasks: tuple[JsonObject, ...] = ()
    active_locks: tuple[JsonObject, ...] = ()
    quiesce_state: JsonObject = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DaemonQuiesceControl:
    lease_sec: float = 10.0
    drain_timeout_sec: float = 3.0


@dataclass(frozen=True, slots=True)
class DaemonResumeControl:
    expected_epoch: Optional[int] = None


@dataclass(frozen=True, slots=True)
class DaemonReloadControl:
    modules: tuple[ModuleId, ...] = ()


@dataclass(frozen=True, slots=True)
class DaemonStopControl:
    force: bool = False


@dataclass(frozen=True, slots=True)
class DaemonWatcherConfig:
    echo_guard: Optional[VfsEchoGuardPort] = None
    space_watch_roots: tuple[HostPath, ...] = ()
    config_watch_roots: tuple[HostPath, ...] = ()
    on_space_changed_task: Optional[TaskId] = None
    on_config_changed_task: Optional[TaskId] = None
    watcher_debounce_sec: float = 0.5
    poll_interval_sec: Optional[float] = None
    space_ignored_dir_names: frozenset[str] = frozenset()
    space_dir_pruner: Optional[Callable[[str], bool]] = None

    def effective_poll_interval_sec(self) -> float: ...


REAP_THRESHOLD: Final[int] = 2


def env_fingerprint() -> str: ...
def record_spawn(cache_dir: HostPath, pid: int) -> None: ...
def bind_daemon_pid(cache_dir: HostPath, pid: int) -> None: ...
def mark_clean_exit(cache_dir: HostPath) -> None: ...
def is_reaping_env(
    cache_dir: HostPath,
    *,
    workspace_root: Optional[HostPath] = None,
    daemon_active: Optional[bool] = None,
) -> bool: ...


class SingleFlightDaemonSpawner(DaemonSpawner):
    """實作 runtime.DaemonSpawner 協定：透過 .cache/daemon/spawn.lock 與 spawn_lease.json 確保並發冷啟動僅拉起唯一 Daemon。"""
    def __init__(
        self,
        cache_dir: HostPath,
        daemon_argv_builder: Callable[[HostPath], Sequence[str]],
        *,
        lease_cooldown_sec: float = 1.5,
        sandbox_restricted: bool = False,
    ) -> None: ...
    def can_spawn_in_environment(self) -> bool: ...
    def try_spawn_background(self, workspace_root: HostPath) -> bool: ...


class IdleTtlMonitor:
    """精確業務空閒計時器（唯讀控制與心跳不續命）。"""
    def __init__(self, ttl_sec: Optional[float]) -> None: ...
    @property
    def ttl_sec(self) -> Optional[float]: ...
    def record_external_activity(self) -> None: ...
    def remaining_sec(self) -> Optional[float]: ...
    def is_expired(self) -> bool: ...


class PeriodicTriggerLoop:
    """支援組態開關閘控 (enabled_config_key)、UTC 持久化基準、長週期偵測、fixed-delay 防堆積與背景異常診斷記錄之定時排程迴圈。"""
    def __init__(
        self,
        *,
        dispatcher: RuntimeDispatcher,
        config_view: Optional[ConfigViewPort],
        can_run_background: Callable[[], bool],
        execute_periodic_task: Callable[[TaskId], None],
        can_run_task: Optional[Callable[[TaskId], bool]] = None,
        on_error: Optional[Callable[[ErrorDetail], None]] = None,
        state_path: Optional[HostPath] = None,
    ) -> None: ...
    def start(self) -> None: ...
    def refresh_schedules(self) -> None: ...
    def has_long_period_task(self, idle_ttl_sec: float) -> bool: ...
    def wake(self) -> None: ...
    def stop(self, *, drain_timeout_sec: float = 3.0) -> None: ...


class WorkspaceDaemon(InboundCallHandler):
    """每專案獨立常駐守護主控外殼（單一條件監督迴圈）。"""
    def __init__(
        self,
        *,
        workspace_root: HostPath,
        cache_dir: HostPath,
        dispatcher: RuntimeDispatcher,
        config_view: Optional[ConfigViewPort] = None,
        watch_config: DaemonWatcherConfig = DaemonWatcherConfig(),
        flight_log_router: Optional[FlightLogRouter] = None,
        daemon_boot_id: str = "",
    ) -> None: ...

    @property
    def quiesce_epoch(self) -> int: ...
    def run_forever(
        self,
        *,
        ttl_override_sec: Optional[float] = None,
        console_mode: bool = False,
        ready_callback: Optional[Callable[[], None]] = None,
    ) -> int: ...
    def request_shutdown(self, *, force: bool = False) -> None: ...
    def quiesce(
        self,
        lease_sec: float = 10.0,
        *,
        drain_timeout_sec: float = 3.0,
    ) -> bool: ...
    def resume_from_quiesce(
        self,
        *,
        expected_epoch: Optional[int] = None,
    ) -> bool: ...
    def drain_background_errors(self) -> tuple[ErrorDetail, ...]: ...
    def snapshot_status(self) -> DaemonStatusSnapshot: ...
    def on_call(
        self,
        stream_id: int,
        payload: JsonObject,
        ack_accepted: Callable[[], bool],
        emit_progress: Callable[[JsonObject], None],
        peer_cancel_token: CancellationToken,
    ) -> tuple[bool, JsonObject]: ...
    def on_control(self, kind: FrameKind, payload: JsonObject) -> JsonObject: ...


# 實作於 core/execution/rpc/channel.py，由 core/execution/daemon/__init__.py 轉發匯出
def query_daemon_control(
    cache_dir: HostPath,
    workspace_root: HostPath,
    kind: FrameKind,
    payload: Optional[JsonObject] = None,
    *,
    timeout_ms: int = 15000,
) -> Optional[JsonObject]: ...
```

### 3.1 `CONTROL_*` 控制訊框回應結構契約 (`WorkspaceDaemon.on_control` / `query_daemon_control`)

- **`CONTROL_STATUS`**：無參數；成功回傳 `{"ok": True, "status": <DaemonStatusSnapshot dict>}`。
- **`CONTROL_QUIESCE`**（`DaemonQuiesceControl`）：成功進入靜默回傳 `{"ok": True, "state": <str>, "epoch": <int>, "teardown_diagnostics": [<ErrorDetail>, ...]}`；排水逾時或狀態不符回傳 `{"ok": False, "state": <str>, "error": "daemon_busy"}`（且絕不吞沒待排空之 `teardown_diagnostics`）。
- **`CONTROL_RESUME`**（`DaemonResumeControl`）：回傳 `{"ok": True, "state": <str>, "restart_required": <bool>, "reloaded": <bool>, "teardown_diagnostics": [<ErrorDetail>, ...]}`（若租約先前已到期自癒而本次未實際重載且無需重啟，回傳 `"reloaded": False, "restart_required": False` 供控制面補發 `CONTROL_RELOAD`）。
- **`CONTROL_RELOAD`**（`DaemonReloadControl`）：啟動預熱（`warming`）或目標靜默期間排入延遲重載回傳 `{"ok": True, "reloaded": False, "deferred": True, "restart_required": False}`（若預熱期間含 `core` 變更則於預熱收尾自動觸發安全停機）；核心異動回傳 `{"ok": True, "reloaded": False, "restart_required": True}` 並排空退出；即時重載完成回傳 `{"ok": True, "reloaded": True, "restart_required": False, "teardown_diagnostics": [<ErrorDetail>, ...]}`；停機排水期間回傳 `{"ok": False, "state": <str>, "error": "daemon_stopping"}`。
- **`CONTROL_STOP`**（`DaemonStopControl`）：不可逆鎖存終止並排空回傳 `{"ok": True, "teardown_diagnostics": [<ErrorDetail>, ...]}`。
- **`CONTROL_REQUEST`**：已退役之跨倉轉發控制訊框，收到時直接回傳 `{"ok": False, "error": "codec_validation_failed", "message": <str>}`。
- **格式驗證失敗**：未知欄位、未知動作、空白識別碼、型別不符或非法 `ModuleId` 一律回傳 `{"ok": False, "error": "codec_validation_failed", "message": <str>}`。

## 4. 必測驗收門檻 (Verification Gate — 對標 `core/tests/test_rc_e2e_{a,b}.py` `RC-01, RC-04, RC-05, RC-06`)

1. **10 進程並發 `auto_spawn` 風暴與唯讀狀態查詢測試**：驗證僅誕生 1 個 Daemon、`daemon.json` 不被誤刪，且 `CONTROL_STATUS` 不續命 TTL。
2. **Idle TTL 邊界同毫秒連入與空閒長連線休眠壓測**：驗證空閒長連線不阻擋到期休眠，且 `_cond` 保證 0 次假收單斷線。
3. **`WARMING` 期間組態/模組異動不漏接、延遲預熱排程自動刷新與 `PeriodicTriggerLoop` 動態啟停 / `fixed-delay` 防堆積測試**。
4. **`core` 異動安全排空退出 + 下次 `auto_spawn` 拉起新版、單一全域靜默租約與租約逾期自癒恢復，以及 `CONTROL_STOP` 釋放扁平診斷回傳測試**。
