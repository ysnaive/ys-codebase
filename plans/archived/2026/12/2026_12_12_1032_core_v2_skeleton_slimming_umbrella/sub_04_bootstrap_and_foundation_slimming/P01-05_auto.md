# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Bootstrap 組裝根與 Foundation 底座精簡瘦身（`sub_04`）  
> 建立日期：2026-12-13  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 移除 `factory.py` 死建核守衛 | 刪除 `_InternalKernelBuildTls`、`_InternalKernelBuildGuard` 與 4 處 `with` 包裹，全倉零殘留引用且所有建核與子核池路徑正常運作。 | P0 | [P00:DR-01] |
| **FR-02** | 收窄 CLI 派發代理契約 | 於 `surface/cli/entrypoint.py` 定義 `CliDispatcherPort` Protocol（`invoke`、`active_turn_count`、`drain_teardown_diagnostics`）並用於 `CliKernelSession.dispatcher`；精簡 `_LazyCliDispatcherProxy` 僅實作 CLI 所需成員，移除 ~22 個未用轉發方法；保留 `test_surface_cli_e2e.py` 快速熱派發與延遲物化驗證。 | P0 | [P00:DR-01] |
| **FR-03** | 統一基本 Symlink 判定並移除 `is_disallowed_reparse_tag` | 自 `foundation/primitives.py` 與 `foundation/__init__.py` 移除 `IO_REPARSE_TAG_SYMLINK`、`IO_REPARSE_TAG_MOUNT_POINT`、`is_disallowed_reparse_tag`；簡化 `observability.py`、`profiler.py`、`sdk/client.py` 改用基本 `os.path.islink` / `FILE_ATTRIBUTE_REPARSE_POINT` 與 `HostPath` 邊界檢查，移除 `O_NOFOLLOW`/`O_NONBLOCK` 樣板；保留 `is_allowed_posix_root_symlink`、`normalize_posix_root_alias` 與 `LogRotator` 建目錄前既有祖先 symlink 檢查（豁免 POSIX 根別名）。 | P0 | [P00:DR-02] |
| **FR-04** | 簡化 `LogRotator` 拔除跨進程 `.lock` 側車鎖 | 移除 `observability.py` 中 Win32 `ctypes` `LockFileEx`/`UnlockFileEx`/`_ObsOverlapped`、`fcntl.flock`、`_cross_process_log_lock` 及 `.lock` 鎖檔；保留進程內 `RLock`、`max_bytes`/`max_lines`/`max_history_files` 滾動輪替、崩潰殘行換行修復、`.tmp -> os.replace` 重試與 `profiler.py` 歷史輪替清理。 | P0 | [P00:DR-03] |
| **FR-05** | 簡化 `MemoryTrackingGuard` 為實例級守衛並保留 `require_pure_*` | 移除 `profiler.py` `_TracemallocGuardState` 全進程單例與雙檢鎖引用計數；`MemoryTrackingGuard` 僅記錄本實例 `_started_by_self`，確保 `enabled=False` 不啟動、外部已啟動 `tracemalloc` 不誤關、異常退出必釋放自有追蹤；顯式保留 `primitives.py` 公開 `require_pure_*` / `require_typed_*` 輔助函式（不做全倉 56 檔批次掃蕩）。 | P0 | [P00:DR-04] |
| **FR-06** | 活規格 1:1 對齊與主計畫文檔收尾 | 同步更新 `foundation.md`、`filesystem/fs.md`、`cli.md`、`composition_and_bootstrap.md` 通過 `Gate 0` 全 18 份 Active Living Specs 1:1 核驗；更新 `core_v2/handoff.md` 與 `core_v2/ROADMAP.md` 呈現最新 LOC、`Honest-but-Buggy` 基線與 `archive/core-v2-hardened` Tag。 | P0 | [P00:DR-05] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `LogRotator` 目標檔本身為 Symlink 或既有父目錄為 Symlink | 仍以基本 `os.path.islink` / `FILE_ATTRIBUTE_REPARSE_POINT` 拒絕寫入並拋 `YscbError(ErrorCode.ACCESS_DENIED, ...)`，絕不覆寫符號連結指向之外部檔案。 |
| **EC-02** | `LogRotator` 多進程同時寫入與輪替同一 JSONL | 不再依賴 `.lock` 旁路檔；寫入使用 `O_APPEND`，歷史搬移遇他進程搶先搬移導致之 `FileNotFoundError` 直接跳過該檔，`.tmp -> os.replace` 遇短暫 `PermissionError` 採退避重試（耗盡則優雅略過該次輪替），維持 `FlightLogRouter` fail-open 永不擊穿業務命令。 |
| **EC-03** | `MemoryTrackingGuard(True)` 於外部已開啟 `tracemalloc` 時進入與離開 | `__enter__` 偵測 `tracemalloc.is_tracing()` 為 `True` 時不設 `_started_by_self`，`__exit__` 不得停止外部既有追蹤；內部異常時仍須關閉自有追蹤。 |
| **EC-04** | `_LazyCliKernelSession` 觸發熱快啟或 Gate 攔截時不得提前物化 `WorkspaceKernel` | `_LazyCliDispatcherProxy` 僅於需要冷核時呼叫 `_session.ensure_kernel()`；`active_turn_count`、`drain_teardown_diagnostics()` 與熱 RPC 攔截維持零建核。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 零回歸與雙模全綠 | `verify_execution_live.py` 全 9 大套件（含 `gate0`、`unplug`、`foundation_fs`、`runtime_daemon`、`surface_sdk`、`surface_cli_e2e`、`rc_e2e` 等）於 `-B` 與 `-O -B` 雙模 100% 通過，0 `ResourceWarning`、0 `SyntaxWarning`。 |
| **NFR-02** | Gate 0 嚴格強型別與純淨性 | 維持 0 `Any`、0 `# type: ignore`、0 `getattr`/`setattr`、0 模組級可變預設狀態、100% Python 3.11+ 標準庫零第三方依賴；18 份活規格 100% 通過 Gate 0 簽名對齊。 |
| **NFR-03** | 空間隔離與範圍守衛 | 1.x 主線（`ys_codebase/source/**`、`docs/**`、`.vscode/settings.json`）與 `foundation/proc.py`、`foundation/codec.py` 核心引擎零誤改；顯式保留 `is_allowed_posix_root_symlink`、`normalize_posix_root_alias` 與 `require_pure_*` / `require_typed_*`。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]` Gate 0 禁反射約束**：`test_gate0.py` 明確禁止 `Any` 與 `getattr`/`setattr`，因此 `_LazyCliDispatcherProxy` 瘦身須透過收窄 `CliDispatcherPort` Protocol 完成，不得以 `__getattr__` 動態代理替代。
- **`[!NOTE]` `CliDispatcherPort` 強制公開匯出與活規格對齊**：因 `CliKernelSession` 位於 `core.surface.cli.__all__` 且供 `surface.bootstrap` 跨套件匯入，新增之 `CliDispatcherPort` 必須無條件匯出於 `core/surface/cli/__init__.py` (`__all__`) 並同步寫入 `core_v2/sub_module_design/surface/cli.md` 簽名塊，滿足 Gate 0 跨套件匯出與 1:1 活規格核驗。
- **`[!NOTE]` Windows `os.replace` 短暫鎖衝突**：移除 `LogRotator` 跨進程 `.lock` 後，多進程並發輪替測試仍會於 Windows/POSIX 並發呼叫 `append_line`；需保留現有 `_replace_with_retry` 並將並發測試收斂為驗證無未捕獲崩潰與日誌可讀。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
CliEntrypoint --(CliKernelSession.dispatcher: CliDispatcherPort)--> _LazyCliDispatcherProxy (invoke / active_turn_count / drain_teardown_diagnostics)
                                                                       ├── fast hot RPC / foreground daemon -> 零建核直派
                                                                       └── cold fallback -> _LazyCliKernelSession.ensure_kernel().dispatcher

LogRotator (foundation/observability.py)
  self._lock (RLock) -> basic is_symlink() guard -> O_APPEND write / atomic .tmp + _replace_with_retry -> .1..N rotation (zero ctypes, zero .lock sidecars)

FlightLogRouter (foundation/profiler.py)
  basic is_symlink() + HostPath containment -> LogRotator -> prune dated/daemon jsonl + .1..N (no .lock sidecar)
  MemoryTrackingGuard -> per-instance _started_by_self -> tracemalloc.start()/stop()
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/surface/cli/entrypoint.py` | Modify | 新增 `CliDispatcherPort` Protocol；收窄 `CliKernelSession.dispatcher` 回傳型別 |
| `core_v2/source/core/core/surface/cli/__init__.py` | Modify | 無條件匯出 `CliDispatcherPort` 至 `__all__`（滿足 Gate 0 跨套件匯出與活規格核驗） |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | 移除 `_InternalKernelBuildTls`/`_InternalKernelBuildGuard` 及 4 處 `scope()`；精簡 `_LazyCliDispatcherProxy` 僅實作 `CliDispatcherPort` 並清理未用匯入 |
| `core_v2/source/core/core/foundation/primitives.py` | Modify | 移除 `IO_REPARSE_TAG_SYMLINK`、`IO_REPARSE_TAG_MOUNT_POINT`、`is_disallowed_reparse_tag`（保留 `is_allowed_posix_root_symlink` / `normalize_posix_root_alias` / `require_pure_*`） |
| `core_v2/source/core/core/foundation/__init__.py` | Modify | 自匯出與 `__all__` 移除上述 3 符號 |
| `core_v2/source/core/core/foundation/observability.py` | Modify | 移除 Win32 `ctypes` `LockFileEx`、`_cross_process_log_lock`、`_lock_file_path` 與 `O_NOFOLLOW`/`O_NONBLOCK` 樣板；改採基本 `is_symlink()` + 建目錄前既有祖先 symlink 檢查（豁免 `is_allowed_posix_root_symlink`）+ 進程內 `RLock` + 原子重試 |
| `core_v2/source/core/core/foundation/profiler.py` | Modify | 移除 `_TracemallocGuardState` 單例與 `ClassVar` 未用匯入；簡化 `_is_path_link_or_reparse`、`_resolve_contained_log_subpath` 與 `_unlink_log_and_sidecars` |
| `core_v2/source/core/core/surface/sdk/client.py` | Modify | 移除 `is_disallowed_reparse_tag` 匯入，於本地 4 行 `_is_symlink_or_reparse_path` 改用 `os.path.islink` / `FILE_ATTRIBUTE_REPARSE_POINT`（嚴守 `sdk` 不可匯入 `filesystem.fs` DAG），並複用 `is_allowed_posix_root_symlink` 移除重複 `_is_allowed_posix_root_link` |
| `core_v2/sub_module_design/foundation/foundation.md` | Modify | 同步 `core.foundation.__all__` 與 `LogRotator` / `MemoryTrackingGuard` 行為規格 |
| `core_v2/sub_module_design/filesystem/fs.md` | Modify | 移除 §1 過期之 `core.foundation.is_disallowed_reparse_tag` 描述 |
| `core_v2/sub_module_design/surface/cli.md` | Modify | 同步 `CliDispatcherPort` 與 `CliKernelSession.dispatcher` 簽名規格 |
| `core_v2/sub_module_design/surface/composition_and_bootstrap.md` | Modify | 同步移除死守衛與精簡 CLI 代理之組裝說明 |
| `core_v2/handoff.md` | Modify | 更新全內核瘦身後實測 LOC、`Honest-but-Buggy` 基線與 `archive/core-v2-hardened` Tag |
| `core_v2/ROADMAP.md` | Modify | 同步 `Core 2.0` 精簡後架構描述（移除已拔除之 `COALESCE`、自重啟交棒、Win32 DACL、側車鎖等舊敘述） |
| `core_v2/tests/test_foundation_fs.py` | Modify | 移除已刪除之 `is_disallowed_reparse_tag` 與 `_TracemallocGuardState` 跨執行緒引用計數測試，對齊 `LogRotator` 新契約 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `CliKernelSession.dispatcher` 型別由 `RuntimeDispatcher` 改為 `CliDispatcherPort`，`RuntimeDispatcher` 與 `_LazyCliDispatcherProxy` 皆結構相容該 Protocol，不破壞任何既有呼叫端且 100% 通過 Gate 0 零反射檢查。
- **[P02:DR-02]** `observability.py` 不引入跨 Domain 依賴（嚴守 `foundation` 零依賴 `filesystem`），於模組內提供極簡私有 `_is_symlink_path(target: Path) -> bool`（`os.path.islink` + Windows `FILE_ATTRIBUTE_REPARSE_POINT`），並供 `profiler.py` 複用，消除重複實作。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core/surface/cli/entrypoint.py (re-exported in core/surface/cli/__init__.py)
_TCliDispOut = TypeVar("_TCliDispOut")

class CliDispatcherPort(Protocol):
    @property
    def active_turn_count(self) -> int: ...
    def drain_teardown_diagnostics(self) -> tuple[ErrorDetail, ...]: ...
    @overload
    def invoke(
        self,
        request: InvokeRequest,
        *,
        output_type: type[_TCliDispOut],
        cancel_token: Optional[CancellationToken] = None,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
    ) -> TaskOutcome[_TCliDispOut]: ...
    @overload
    def invoke(
        self,
        request: InvokeRequest,
        *,
        output_type: None = None,
        cancel_token: Optional[CancellationToken] = None,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
    ) -> TaskOutcome[JsonValue]: ...
    def invoke(
        self,
        request: InvokeRequest,
        *,
        output_type: Optional[type[_TCliDispOut]] = None,
        cancel_token: Optional[CancellationToken] = None,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
    ) -> TaskOutcome[_TCliDispOut] | TaskOutcome[JsonValue]: ...

class CliKernelSession(Protocol):
    @property
    def dispatcher(self) -> CliDispatcherPort: ...

# core/foundation/profiler.py
class MemoryTrackingGuard:
    def __init__(self, enabled: bool) -> None: ...
    def __enter__(self) -> MemoryTrackingGuard: ...
    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None: ...
```

- **移除之公開/半公開符號**：`core.foundation.primitives` / `core.foundation.__all__` 移除 `IO_REPARSE_TAG_MOUNT_POINT`、`IO_REPARSE_TAG_SYMLINK`、`is_disallowed_reparse_tag`。
- **錯誤與例外契約 (Error & Exception Contracts)**：`LogRotator` 偵測目標檔或父目錄為 Symlink 時維持拋 `YscbError(ErrorCode.ACCESS_DENIED, ...)`；`MemoryTrackingGuard(enabled)` 非純 `bool` 拋 `ValueError`；`FlightLogRouter` 所有磁碟異常維持 fail-open。
- **階段決策紀錄**：`[P03:DR-01]` `RuntimeDispatcher` 本身簽名零變動，僅收窄 `CliKernelSession.dispatcher` 消費端介面與 `_LazyCliDispatcherProxy` 實作面。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 與 EC-01 ~ EC-04 全數映射至具體異動檔案與驗證項。
- [x] **邊界防護**：保留基本 Symlink 保護、進程內鎖、原子重試與外部 `tracemalloc` 所有權保護。
- [x] **依賴純淨**：嚴守 Domain 1~6 單向 DAG，零新增跨層依賴，零 `Any`/反射。
- **靈魂拷問與防護解法**：
  1. `LogRotator` 拔除跨進程 `.lock` 後，`test_foundation_fs.py` L1110 多進程並發測試於 Windows 上可能因多進程同時輪替產生 `FileNotFoundError`（他進程先移走 `src_h`）或短暫 `PermissionError`？解法：歷史搬移遇 `FileNotFoundError` 直接跳過、`.tmp -> os.replace` 保留 `_replace_with_retry` 退避重試（耗盡則優雅略過該次輪替），確保日誌寫入不崩潰且現有主檔可讀。
  2. `test_foundation_fs.py` L687 有測試驗證 `LogRotator` 拒絕 symlinked parent directory（`anc_ext_dir / "nested"`）？解法：`_verify_log_path_not_symlink` 檢查 `target` 與 `target.parent`（及建立缺失父目錄前檢查既有祖先是否為 symlink），以 ~10 行精簡邏輯覆蓋基本 symlink 防護，無需 70 行 `O_NOFOLLOW | O_NONBLOCK` + `fstat` 樣板。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格 (Foundation / FS)** | `core_v2/sub_module_design/{foundation/foundation,filesystem/fs}.md` | Modify | 移除 3 個 reparse 符號與過期引用，更新 `LogRotator` 與 `MemoryTrackingGuard` 不變量 |
| **活規格 (CLI / Bootstrap)** | `core_v2/sub_module_design/surface/{cli,composition_and_bootstrap}.md` | Modify | 新增 `CliDispatcherPort`，同步 `_LazyCliDispatcherProxy` 與移除 `_InternalKernelBuildGuard` |
| **Core 2.0 總覽與路線圖** | `core_v2/{handoff.md,ROADMAP.md}` | Modify | 刷新 4 刀瘦身後真實 LOC、`Honest-but-Buggy` 憲法與 `archive/core-v2-hardened` 基線 |
| **微觀註解** | 受影響 `.py` 模組與類別 Docstring | Modify | 清除所有已移除鎖/守衛/reparse 之過期註解 |
| **發布日誌** | `CHANGELOG.md` | Modify | P07 結案時彙總 `sub_04` 與主計畫完成摘要 |

- **決策定稿**：**[P04:DR-01]** 嚴格遵守單次寫檔 `<= 150` 行規範，先執行 Pre-Code 盲審再動刀代碼與文檔。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：執行 Pre-Code 盲眼規格審查並確認零憲法/追溯衝突（首次盲審修正 4 項規格瑕疵後複審 `REVIEW_STATUS: PASSED`）。
- [x] **TASK-02**：實作 `surface/cli/entrypoint.py`、`surface/cli/__init__.py` 與 `surface/bootstrap/factory.py`（FR-01、FR-02；移除 `_InternalKernelBuildGuard`、新增 `CliDispatcherPort` 並精簡 `_LazyCliDispatcherProxy` 與 12 個未用匯入）。
- [x] **TASK-03**：實作 `foundation/{__init__,primitives,observability,profiler}.py` 與 `surface/sdk/client.py`（FR-03、FR-04、FR-05；移除 `is_disallowed_reparse_tag`、Win32 `ctypes` `LockFileEx`、`.lock` 側車鎖與 `_TracemallocGuardState` 單例）。
- [x] **TASK-04**：更新 `core_v2/tests/test_foundation_fs.py`，執行全 9 大套件 `-B` 與 `-O -B` 完整雙模實測驗證（9/9 雙模全綠、`0 ResourceWarning`、`0 SyntaxWarning`）。
- [x] **TASK-DOC**：同步更新 `core_v2/sub_module_design/{foundation/foundation,filesystem/fs,surface/cli,surface/composition_and_bootstrap}.md`、`core_v2/{handoff,ROADMAP}.md` 與源碼 Docstring，全 18 份活規格通過 Gate 0（FR-06）。

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
