---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/core/core/foundation"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
  - "./filesystem.md"
  - "./metadata.md"
  - "../_project/ARCHITECTURE.md"
last_updated: "2027-01-02"
---

# `core.foundation`：零依賴底座、編解碼、可觀測性與進程原語

`core.foundation` 是整個 `core` 微內核的最底層基礎域，**100% 僅依賴 Python 3.11+ 標準庫**，向所有上層功能域提供不可變值物件、結構化錯誤、強型別編解碼、確定性 DAG 編譯、協作取消、結構化日誌、效能剖析與跨平台受管進程樹原語。

---

## 1. 模組邊界與內部依賴拓撲

- **允許依賴**：僅 Python 3.11+ 標準庫。
- **禁止依賴**：`filesystem/*`、`metadata/*`、`packaging/*`、`execution/*`、`surface/*`。
- **門面不變量**：`core.foundation.__init__` 採 PEP 562 惰性匯入（`_LAZY_EXPORTS` 與排序 `__all__` 嚴格一致，由 `__getattr__`/`__dir__` 按需載入 `proc`/`profiler`/`codec` 等重型子模組；維持零執行期 I/O 與零全域可變單例）。

```mermaid
flowchart TD
    P["primitives.py<br/>值物件 / 路徑與重解析點守衛 / 控制面常數"]
    EP["env_policy.py<br/>AI/CI 環境策略 / 工具鏈白名單 / 憑證清洗"]
    JS["json_strict.py<br/>嚴格 int64/UTF-8 JSON 編解碼"]
    GM["glob_matcher.py<br/>線性時間 POSIX Glob 編譯器"]
    RA["_rss_abi.py<br/>跨平台 Win32/Darwin/Linux RSS ABI"]
    E["errors.py<br/>ErrorCode / ErrorDetail / YscbError"]
    D["dag.py<br/>DagNodeSpec / CompiledDag / compile_dag"]
    C["codec.py<br/>DataclassCodec / SchemaExporter"]
    O["observability/<br/>cancel / streams / rotator / locale"]
    PR["proc.py<br/>ManagedProcessTree / SignalWakeupGuard"]
    PF["profiler/<br/>rss / redaction / session / flight_log"]

    EP --> P
    JS --> P
    GM --> P
    D --> P
    C --> P
    C --> JS
    C --> E
    O --> P
    O --> E
    PR --> P
    PR --> EP
    PR --> RA
    PR --> E
    PF --> O
    PF --> P
    PF --> EP
    PF --> JS
    PF --> RA
    PF --> E
```

| 內部模組 | 核心職責 | 主要公開符號 |
| :--- | :--- | :--- |
| `primitives.py` | 不可變領域識別符與值物件、Windows 重解析點標籤精準過濾、跨平台路徑區段安全與宿主控制面檔名常數 | `ModuleId`、`TaskId`、`EventId`、`HostPath`、`SemVer4`、`VersionConstraint`、`SemanticUri`、`SpaceId`、`SpacePath`、`SnapshotGen`、`EnvHash`、`HOST_CONTROL_FILENAMES`、`SCALAR_VO_TYPES`、`TYPE_ALIAS_TYPES`、`is_stat_symlink_or_reparse`、`is_path_symlink_or_reparse` |
| `env_policy.py` | 公開／私有環境變數白名單、工具鏈環境消毒、Agent/CI 環境與 `YSCB_CALLER_MODE` 優先序偵測 | `PUBLIC_ENV_ALLOWLIST`、`TOOLCHAIN_ENV_ALLOWLIST`、`extract_toolchain_env`、`read_public_env_value`、`detect_host_dialect_from_env`、`matches_ci_env`、`matches_agent_env`、`resolve_explicit_caller_mode_token` |
| `json_strict.py` | 嚴格 int64/UTF-8 JSON 解析、深拷貝與跨版本遞迴型別別名 | `JsonValue`、`JsonObject`、`strict_parse_json_value`、`strict_parse_json_object`、`clone_strict_json_object`、`reject_nonfinite_json_constant` |
| `glob_matcher.py` | 線性時間 POSIX Glob 動態規劃編譯器 | `compile_posix_glob_matcher` |
| `errors.py` | 跨子系統正規錯誤碼、診斷負載、標準例外階層與 UTF-8 孤立代理消毒 | `ErrorCode`、`ErrorDetail`、`YscbError`、`EventCycleError`、`CallCycleError`、`TaskCancelledException`、`is_fatal_error_code` |
| `dag.py` | 零 I/O、零鎖之確定性偏序 DAG 編譯器（雙向夾層、終端封閉、波次與最小閉環） | `DagNodeSpec`、`CompiledDag`、`DagCycleError`、`compile_dag` |
| `codec.py` | 純標準庫雙向強型別編解碼器、敏感欄位標記與 JSON Schema Draft 2020-12 導出器 | `DataclassCodec`、`SchemaExporter`、`secret_field`、`resolve_dataclass_init_hints`、`infer_sequence_element_dataclass` |
| `observability/` | 協作式取消權杖、截止時間守衛與 UTC 時間戳（`cancel.py`）、標準流隔離（`streams.py`）、跨進程原子日誌輪替（`rotator.py`）與多語系查表（`locale.py`） | `CancellationToken`、`DeadlineGuard`、`ProgressEvent`、`now_utc_and_epoch_ms`、`guard_standard_streams`、`LogRotator`、`LocaleCatalog` |
| `profiler/` | 跨平台 RSS 探測（`rss.py`，與 `proc.py` 共用 `_rss_abi.py`）、宣告式機密脫敏引擎（`redaction.py`）、無全域單例階層式剖析器（`session.py`）與 3 軌 JSONL 飛行日誌路由（`flight_log.py`） | `Profiler`、`ProfilerSession`、`NullProfiler`、`MemoryTrackingGuard`、`ProfilerRingBuffer`、`ConditionalValueRedactionRule`、`CliRedactionFlagSpec`、`FlightLogRouter` |
| `proc.py` | 跨平台子進程樹連坐監管、分離背景啟動、防殭屍存活探測與主執行緒訊號協調 | `ManagedProcessTree`、`spawn_detached`、`SignalWakeupGuard`、`is_process_alive`、`get_process_start_tag`、`build_isolated_python_env` |

---

## 2. 基礎值物件、路徑安全與環境變數憲法

### 2.1 核心不可變值物件不變量
所有領域值物件皆採 `@dataclass(frozen=True, slots=True)`，並於建構期完成正規化與邊界驗證（下游受信任區無須重複檢查）：

- **`SemVer4` 與 `VersionConstraint`**：
  - 三段輸入（`"1.2.3"`）自動正規化為 `SemVer4(1, 2, 3, 0)`；`"1.2.3.build"` 設 `is_build=True, revision=0`。
  - 優先級規則：正式數值版高於開發建置版（`1.2.3.0 > 1.2.3.build`），正式版高於預發佈版（`1.2.3.0 > 1.2.3.0-beta.1`）。
  - `VersionConstraint` 支援逗號交集（AND）；`^X.Y.Z` 與 `~=X.Y.Z` 鎖定同 Major（`>=X.Y.Z.0, <(X+1).0.0.0`），四段 `revision` 遞增不破壞同 `(major, minor, patch)` 相容性。
- **`SemanticUri` 與路徑區段守衛**：
  - 強制顯式 `scheme://`（無隱式預設協議），逐區段經 `validate_relative_segment` 封鎖 `..`、路徑分隔符、NTFS `:` 替代資料流、尾隨點號／空白與 Windows 保留裝置名稱。
  - 僅首段允許 `@` 作為模組自省佔位符，並透過 `SemanticUri.bind_module` 顯式展開。
- **`HostPath`**：
  - 建構時拒絕空路徑、相對半限定路徑與 Windows 裝置前綴（`\\.\` / `\\?\`）；保留 `.venv/bin/python` 頂層啟動器符號連結本身，避免破壞同層 `pyvenv.cfg` 解析。
  - 透過平台正規化 `comparison_key` 提供跨平台決定性相等與雜湊。
- **Windows 重解析點精準過濾**：`is_stat_symlink_or_reparse` 與 `is_path_symlink_or_reparse`（並經 `core.surface.sdk.advanced` 轉匯供跨模組共用）於 Windows 檢核 `FILE_ATTRIBUTE_REPARSE_POINT` 後依 `st_reparse_tag` 僅攔截 `WIN_IO_REPARSE_TAG_SYMLINK`（`0xA000000C`）與 `WIN_IO_REPARSE_TAG_MOUNT_POINT`（`0xA0000003`），放行 OneDrive／WOF 雲端佔位符；下層防連結安全刪樹由 `core.filesystem.fs.robust_rmtree_nofollow` 統一承接。
- **嚴格 JSON 邊界與跨版本遞迴型別別名**：
  - `strict_parse_json_value`、`strict_parse_json_object`、`reject_nonfinite_json_constant`、`clone_strict_json_object` 與 `validate_wire_json_object` 嚴格分離 `bool` 與 `int`、限制 int64 範圍（`INT64_MIN`..`INT64_MAX`）、拒絕 `NaN`/`Infinity`、消毒孤立 UTF-16 Surrogate，並強制巢狀深度上限（使用者負載 `MAX_USER_JSON_DEPTH = 128`、信封 `MAX_ENVELOPE_JSON_DEPTH = 134`、解析 `MAX_PARSE_JSON_DEPTH = 136`）。
  - `JsonValue`（及 `dag.py` 的 `DagSortKey`）於 Python 3.12+ 採 PEP 695 `typing.TypeAliasType`（Python 3.11 維持 `__forward_module__` 回退），使跨模組 `get_type_hints()` 在 Python 3.14（PEP 649 / `annotationlib`）下亦不會於消費端作用域求值內嵌前向參照；統一公開 `TYPE_ALIAS_TYPES` 與 `SCALAR_VO_TYPES` 供編解碼器、SDK 與 CLI 索引編譯器共用，`is_valid_type_annotation` 同步支援 `TypeAliasType`。
- **Agent / CI 環境與 `YSCB_CALLER_MODE` 優先序單一真相**：`EXPLICIT_CALLER_MODE_ALIASES`、`EXPLICIT_CALLER_MODE_RANK`、`normalize_upper_env`、`resolve_explicit_caller_mode_token`、`detect_host_dialect_from_env`、`matches_ci_env` 與 `matches_agent_env` 集中收斂 CLI `caller_mode` 與 Tier 1 Worker 環境偵測規則。

### 2.2 環境變數命名與存取邊界

| 分類 | 命名慣例 | 內部存取與消毒機制 |
| :--- | :--- | :--- |
| **公開環境覆寫旗標** | `YSCB_*`（無前導底線） | 集中登記於 `PUBLIC_ENV_ALLOWLIST`（11 項完整清冊見 [reference.md](./reference.md)），統一經 `read_public_env_value` / `is_public_env_truthy` 讀取。 |
| **內核／工具私有變數** | `_YSCB_*`（前導底線） | 僅供內核跨進程傳遞內部訊號、沙盒標記或憑證（`PRIVATE_ENV_PREFIX = "_YSCB_"`）；呼叫端環境消毒層依前綴整批封殺外部注入。 |
| **開發工具鏈透傳變數** | `TOOLCHAIN_ENV_ALLOWLIST` | 由 `extract_toolchain_env` 與 `build_isolated_python_env` 受控篩選（23 項），同時剝除內嵌憑證、命令注入字元與 `PYTHON_LAUNCHER_HIJACK_ENV_KEYS` 劫持鍵。 |

---

## 3. 錯誤階層、編解碼器與確定性 DAG

### 3.1 結構化錯誤體系（`errors.py`）
`ErrorCode` 定義 33 項跨子系統正規錯誤碼（完整清單與退出碼對照見 [reference.md](./reference.md)）：

- `ErrorDetail` 承載 `(code, message, remediation, source_task)`，透過 `ErrorDetail.raise_as_exception` 還原對應例外（`CallCycleError`、`EventCycleError`、`TaskCancelledException` 或 `YscbError`）。
- `is_fatal_error_code` 標記會強制中止單輪事件級聯與同步呼叫鏈的致命錯誤碼；所有診斷文字與例外摘要皆經 `sanitize_utf8_text` / `safe_exception_summary` 清除孤立代理字元。

### 3.2 `DataclassCodec` 與 `SchemaExporter`（`codec.py`）
- **雙向強型別編解碼**：`DataclassCodec` 原生支援 `@dataclass`、基礎泛型參數替換、遞迴型別、宣告序 `Union` 解碼、`Enum`、`Literal` 與 `primitives.py` 全系列值物件（`ModuleId`、`TaskId`、`EventId`、`HostPath`、`SemVer4`、`VersionConstraint`、`SemanticUri`、`SpaceId`、`SpacePath`、`SnapshotGen`、`EnvHash`）。
- **防禦與記憶體安全不變量**：
  - 靜態 Schema 預檢封鎖 `typing.Any`、`ClassVar` 與非法映射鍵型別；解碼拒絕未知欄位與重複鍵碰撞；編碼偵測執行期循環參照。
  - 全域中繼快取以 `WeakKeyDictionary` / `WeakSet` 實作，涉及 `.<locals>.` 或外部 `localns` 之型別不寫入全域快取；模組熱卸載時可透過 `DataclassCodec.evict_module_prefix` 連同標準庫 `typing` 內部泛型快取及模組所屬 `TypeAliasType` 一併釋放。
  - **Python 3.14（PEP 649）註記解析**：`resolve_dataclass_init_hints` 與 `infer_sequence_element_dataclass` 於 Python 3.14+ 經 `annotationlib.get_annotations` 依 `Format.FORWARDREF` / `Format.STRING` 讀取目標自身註記（舊版經 `inspect.get_annotations`），避免未啟用 `from __future__ import annotations` 類別遺失自身註記或觸發未包裝 `NameError`；`TypeVar` 上界檢查（`_type_satisfies_bound`）亦展開 `TypeAliasType`。
- **JSON Schema 導出**：`SchemaExporter.export` 產出標準 JSON Schema Draft 2020-12（`$defs` 展開、物件預設 `additionalProperties: false`、`Annotated` 描述萃取），並自動將 `secret_field`（`SECRET_FIELD_METADATA_KEY = "yscb_secret"`）標記欄位之非空預設值隱匿。

### 3.3 確定性偏序 DAG（`dag.py`）
`compile_dag` 為純函數（零 I/O、零鎖），接收 `DagNodeSpec(id, after, before, sealed)` 並產出不可變 `CompiledDag`：
- 支援雙向 `after` / `before` 夾層插入與平行邊去重；`sealed=True` 節點禁止被其他節點前置／後置突破終端邊界。
- 以 Kahn 演算法結合最小堆積（`key_fn`）產出完全決定性的線性序 `order` 與可平行批次 `waves`，並支援 `reverse_order`、`rank`、`direct_dependencies`、`direct_dependents`、`ancestors` 與 `descendants` 查詢。
- 偵測到有向環時以三色 DFS 還原確定性最小閉環（依 `on_cycle` 策略拋出 `DagCycleError` 或記錄於 `CompiledDag.cycle` 並附加剩餘節點）。

---

## 4. 可觀測性、效能剖析與受管進程樹

### 4.1 取消、截止時間、日誌輪替與多語系（`observability/`）
- **`CancellationToken` 與 `DeadlineGuard`**：
  - `CancellationToken` 區分一般取消與搶佔（`is_preempted`）；觸發取消時於鎖內抽離回呼並於鎖外執行（`cancel_deferred` / `run_callbacks`），防止回呼反查外部鎖引發 ABBA 死鎖；支援透過 `CancellationToken.combine` 組合多權杖並回傳解除函式。
  - `DeadlineGuard.from_timeout_ms` 基於單調時鐘計算剩餘毫秒，所有等待時間皆經 `clamp_wait_sec` / `clamp_positive_sec` 限制於 `MAX_SAFE_WAIT_SEC`（7 天上限）內。
- **`guard_standard_streams`**：以執行緒局部代理隔離任務雜散 `print` 輸出，引用計數歸零自動卸載。
- **`LogRotator`**：預設 `max_bytes=524288`、`max_history_files=5`；強制以 `\n` 切行（避免 `\u2028`/`\u2029` 破壞 JSONL）、設定 `os.set_inheritable(fd, False)`、以單向鎖序 `RLock` -> 跨進程鎖（Win32 `msvcrt.LK_NBLCK` / POSIX `fcntl.flock`）、基本 Symlink 檢查、`O_APPEND` 追加與 `.tmp -> os.replace` 完成原子輪替。
- **`LocaleCatalog`**：嚴格依顯式語系鏈查表（零隱式父語系猜測），`{placeholder}` 遞迴展開深度上限為 `MAX_LOCALE_INTERPOLATION_DEPTH = 5`（防環不崩潰）並支援 `{{` / `}}` 轉義。

### 4.2 階層式剖析、脫敏與 3 軌飛行日誌（`profiler/`）
- **`ProfilerSession` / `NullProfiler`**：採實例私有 `threading.local` 堆疊（無全域單例），將 `inspect.currentframe()` 來源採樣移至鎖外降低競爭；離開 Scope 自動拆算 `self_ms` / `total_ms`，`ProfilerSession.merge_subtree` 合併子進程剖析樹時自動扣除子樹耗時避免重複計數；`MemoryTrackingGuard` 以實例級所有權守衛避免誤關外部既有 `tracemalloc`；跨平台 RSS 探測經 `_rss_abi.py` 共用 Win32/Darwin（`proc_pidinfo` 即時值）/Linux `/proc` ABI 並統一正規化為 KiB（`read_process_rss_kb` / `read_pid_rss_kb`）。
- **敏感資訊脫敏**：`redact_sensitive_value` 與 `redact_cli_args` 依 `is_sensitive_key` 與內嵌憑證特徵進行非變異遮罩；上層 CLI 旗標與命令槽位條件脫敏規則透過不可變 `CliRedactionFlagSpec` 與 `ConditionalValueRedactionRule` 宣告式注入（預設保留 `DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES` 保底，確保 Daemon/Worker 未注入路徑仍安全脫敏）。
- **`FlightLogRouter`（3 軌 JSONL 路由）**：分別路由 `daemon`（`DaemonLogRecord`）、`daily`（`DailyEventRecord`）與 `perf`（`ExecutionTraceRecord`），支援選配注入 `CliRedactionFlagSpec`；預設 `FlightLogConfig(max_bytes_per_file=5242880, max_history_files=3, retention_days=7, max_daemon_files=10, slow_threshold_ms=1000.0, respect_sandbox=True)`。在沙盒環境（`_YSCB_TEST_SANDBOX` / `YSCB_TEST_SANDBOX`）預設靜音，除非設定 `_YSCB_FORCE_FLIGHT_LOGS` 或 `respect_sandbox=False`；寫盤前強制脫敏且採 fail-open 保護主流程。

### 4.3 跨平台進程樹監管與訊號喚醒（`proc.py`）
- **`ManagedProcessTree`**：Windows 綁定 Job Object（允許明確 `CREATE_BREAKAWAY_FROM_JOB` 以支援 `spawn_detached`，其餘子進程樹隨 Job 關閉連坐終止）；POSIX 以獨立 Session / PGID 搭配 `_YSCB_TREE_ID` 環境標記追捕孤兒進程，並於結束時以 `WNOWAIT` 預檢根進程防 PGID 重用競態；Windows 以 `WaitForSingleObject(0)` 優先判活，防 `exit(259)` 觸發 `STILL_ACTIVE` 誤判。
- **`spawn_detached`**：透過短命中繼進程與獨立 `stdin` 負載傳遞實現零句柄洩漏之背景守護進程啟動。
- **`SignalWakeupGuard`**：於主執行緒安裝 OS 訊號處理器並經無鎖 `SimpleQueue` 喚醒背景派發執行緒（支援首次與第二次訊號分別回呼），退出時還原原處理器。
