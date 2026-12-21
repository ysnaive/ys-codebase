# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 下游解鎖、運行時加固與結構純化 (`sub_07_core_hardening_and_refactor`)  
> 建立日期：2026-12-21  
> 所屬主計畫：`2026_12_20_1805_ast_v2_engine`  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | Gate 0 同檔友元與 `WeakKeyDict` 清理 | 放寬 `test_core_architecture.py` 允許同 `.py` 檔模組級友元函式存取該檔類別 `_attr`（仍禁跨檔）；清除 9 個檔案的同檔 `WeakKeyDictionary` 側門 | P0 | [P00:DR-01] |
| **FR-02** | Domain 3 後門遷出與 `YscbClient` 修復 | 將 `metadata/contributes/{workspace_builtins,surface_helpers}.py` 中 29 個 Runtime/Surface 註冊表遷至 `surface/sdk` 與 `execution/runtime`，以 DI 取代 5 個 `WeakKeyDict`/`WeakSet`；未先 import `bootstrap` 直接呼叫 `YscbClient` 時自動惰性註冊 session factory | P0 | [P00:DR-01] |
| **FR-03** | 上帝檔模組化拆分 | 將 `system_module.py` 拆為 6 檔、`factory.py` 拆為 5 檔，透過 `bootstrap/__init__.py` 維持公開 API 100% 相容，通過 Gate 0 與 `verify_repo_meta.py` | P0 | [P00:DR-01] |
| **FR-04** | SQLite FTS5 解鎖 (`A1`) | `_STG_SAFE_USER_READ_PRAGMAS` 補入 `"data_version"`，`ModuleDatabase` 遷移與 `SnapshotReader` 支援 `fts5` 建表、寫入與 `MATCH`/`bm25` | P0 | [P00:DR-02] |
| **FR-05** | Config 機敏遮蔽與 Schema 預設層 (`A2`) | `_cfg_redact_merged_node` 僅遮蔽 `writeOnly`/`x-yscb-secret`/敏感鍵名，非機敏 `local` 鍵回傳真值；`ConfigStore` 合併 `extract_json_schema_defaults()` 作為最低層 | P0 | [P00:DR-02] |
| **FR-06** | 聯集空間可見性與 `space.scan` (`A3`/`A4`) | 同工作區非 `core` 模組可存取並 JIT 掃描聯集空間（`owner == ""`）與可見外部空間，且 `config://` 不列為 `hidden_schemes` | P0 | [P00:DR-04] |
| **FR-07** | Watcher 節奏與 `patch_paths` 真增量 (`C4`) | 預設 `effective_poll_interval_sec=1.0s` + 前景讓步 + 擴充忽略目錄（含 `yscb_root`）；`SpaceScanner.patch_paths()` 支援新檔、多入口、聯集空間真 $O(k)$ 增量且不急切掃描無快照空間 | P0 | [P00:DR-03] |
| **FR-08** | 實證背景回收偵測與 `WorkerMemoryHealthMonitor` (`C5`) | 移植 v1 `spawn_probe.json` 實證回收偵測（`REAP_THRESHOLD=2`）；新增 `read_pid_rss_kb` / `read_host_memory_info` 與 `HotWorkerPool.sweep_idle_worker_memory()`，Daemon 每 30s 僅於空閒時原子回收膨脹 Worker 且不重設 Idle TTL | P0 | [P00:DR-01] |
| **FR-09** | Core 契約與 CLI P1 補齊 | `core.compile_contracts` 對 `core` 以子進程編譯 `source_dir`；`YSCB_AGENT_MODEL` 加入環境白名單；`ScopedVfs` 支援 `executable` 參數；`yscb.py` 實檢 `BOOTSTRAP_PROTOCOL_VERSION`；`parse_locale_chain_tokens` 恢復 OS 語系偵測；`daemon start` 補 `--ttl/-t` 並隱藏 `--supervisor`；`core` 更新時以新子進程執行 `@on_migrate` | P1 | [P00:DR-01] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `config.local.json` 含 `secret_field` / `api_key` 與一般設定共存 | 跨模組 `core.config.get` 僅將機密鍵遮蔽為 `"[REDACTED]"`，一般設定回傳真實值；`config.local://` VFS 跨模組直讀仍嚴格拋 `ACCESS_DENIED` |
| **EC-02** | `WorkerMemoryHealthMonitor` 觸發回收瞬間有新請求進入 | `_ActiveWorkerHandle.try_detach_if_idle()` 於 `_cond` 下原子檢查 `_healthy_in_flight == 0`，若有併發請求立即中止回收確保零掉單 |
| **EC-03** | 沙盒終端連續 2 次回收背景 Daemon | `spawn_probe.json` 記錄同 `hostname|platform` 連續回收達門檻即停用自動拉起並附可操作提示；`YSCB_FORCE_DAEMON=1` 可強制覆寫 |
| **EC-04** | Launcher 與已安裝 `core` 的 `BOOTSTRAP_PROTOCOL_VERSION` 不相容 | `yscb.py` 捕獲版本不符並輸出結構化修復指引（非裸 `TypeError`） |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 依賴與純淨度 | Core 2.0 維持 100% 純 stdlib、0 `typing.Any`、0 `print`、0 `ResourceWarning`，`verify_repo_meta.py` 1:1 活規格全綠 |
| **NFR-02** | 檔案規模 | `system_module.py` 與 `factory.py` 拆後單檔皆控制在 `<= 1,500` 行內；Gate 0 DAG 與零死匯入全綠 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** Gate 0 `_assert_no_unused_top_imports` 僅豁免 `__init__.py`，拆分後的子模組不可保留純 re-export shim。
- **`[!NOTE]`** `test_core_architecture.py` 強制所有 `ctypes` 宣告位於模組頂層平台分支且 `.argtypes` 必為 tuple/list/None。
- **`[!NOTE]`** `WorkspaceDaemon._run_supervisor_loop` 執行記憶體巡檢時絕不可呼叫 `record_external_activity()`，否則 Idle TTL 永不觸發。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
Stage 1 (Clean DI & Boundaries):
  test_core_architecture.py (same-file friend rule) -> remove 9 WeakKeyDicts
  metadata/contributes/{workspace_builtins,surface_helpers}
    --evict 29 runtime/surface registries--> surface/sdk + execution/runtime

Stage 2 (Bootstrap Split + Foundation/FS/Config P0/P1):
  system_module.py (4843L) -> 6 files (contracts/render/access/pkg_ops/groups/module)
  factory.py (4584L)       -> 5 files (provider_adapter/contract_compiler/space_sync/lazy_sessions/factory)
  database.py (FTS5 data_version) | matrix.py (secret-only redaction + defaults + OS locale)
  watcher.py + scanner.py (ignored dirs + true O(k) patch_paths) | proc.py (RSS + HostMem)

Stage 3 (Daemon/Runtime + Bootstrap P0/P1):
  daemon/service.py + worker_pool.py (1.0s poll + fg yield + spawn_probe + WorkerMemoryHealthMonitor)
  system_access/groups/pkg_ops/contract_compiler + yscb.py (union space + scan + subprocess compile + proto check)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/core/tests/test_core_architecture.py` | Modify | 允許同檔友元函式存取該檔類別 `_attr`（仍禁跨檔） |
| `core_v2/yscb/source/core/core/{execution/runtime/{gates,module_slot},filesystem/{space/registry,vfs/{mount,provider,readonly}},packaging/{env/pool,installer/{deployer,provider}}}.py` | Modify | 移除 9 處同檔 `WeakKeyDictionary` 側門 |
| `core_v2/yscb/source/core/core/metadata/contributes/{workspace_builtins,surface_helpers,__init__}.py` | Modify | 遷出 29 個 Runtime/Surface 服務定位器後門 |
| `core_v2/yscb/source/core/core/execution/runtime/{services,dispatcher,turn_session,worker_pool,contracts,__init__}.py` | Modify | 承接跨工作區 TLS、Locale Dialect、DI 鉤子與 `WorkerMemoryHealthMonitor` |
| `core_v2/yscb/source/core/core/surface/sdk/{client,declarative,advanced,__init__}.py` | Modify | 承接 SDK IoC factory 與 `YscbClient` 惰性 bootstrap 註冊 |
| `core_v2/yscb/source/core/core/surface/bootstrap/{system_contracts,system_render,system_access,system_pkg_ops,system_groups,system_module,provider_adapter,contract_compiler,space_sync,lazy_sessions,factory,__init__}.py` | New / Modify | 拆分上帝檔、開放聯集空間/`space.scan`、子進程 `compile_contracts`、新進程 `core` 遷移與 `--ttl` |
| `core_v2/yscb/source/core/core/filesystem/{storage/database,fs/{atomic,watcher},vfs/scoped,space/scanner}.py` | Modify | FTS5 `data_version`、`executable` 旗標、Watcher 忽略清單與真 $O(k)$ `patch_paths` |
| `core_v2/yscb/source/core/core/metadata/config/matrix.py` | Modify | 僅遮蔽機敏 `local` 欄位、補 Schema defaults 與 OS 語系偵測 |
| `core_v2/yscb/source/core/core/foundation/{primitives,proc,__init__}.py` | Modify | `YSCB_AGENT_MODEL`、`read_pid_rss_kb`、`HostMemorySnapshot`、`read_host_memory_info` |
| `core_v2/yscb/source/core/core/execution/daemon/service.py` | Modify | 1.0s 輪詢 + 前景讓步、`spawn_probe.json` 實證回收偵測、30s 空閒記憶體回收巡檢 |
| `core_v2/yscb.py` & `core/surface/cli/entrypoint.py` | Modify | 實檢 `BOOTSTRAP_PROTOCOL_VERSION` 並輸出結構化修復指引 |
| `core_v2/_meta/sub_module_design/{foundation/foundation,metadata/contributes,execution/runtime,surface/{sdk,composition_and_bootstrap}}.md` | Modify | 同步活規格 1:1 校驗 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `system_module.py` 與 `factory.py` 拆分子模組僅由 `core/surface/bootstrap/__init__.py` 統一 re-export，不在原檔殘留未引用 shim（遵守 Gate 0 `_assert_no_unused_top_imports`）。
- **[P02:DR-02]** `WorkerMemoryHealthMonitor` 透過 `Tier1WorkerPool.sweep_idle_worker_memory()` 暴露於 `execution/runtime` 契約層，避免 `daemon` 反向匯入 `worker_pool`；回收僅在 `_healthy_in_flight == 0` 下原子執行且不碰 `_idle_monitor`。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core.foundation.proc / core.foundation
@dataclass(frozen=True, slots=True)
class HostMemorySnapshot:
    total_kb: int
    available_kb: int
    available_ratio: float

def read_pid_rss_kb(pid: int) -> int: ...
def read_host_memory_info() -> Optional[HostMemorySnapshot]: ...

# core.execution.runtime.contracts / core.execution.runtime
@dataclass(frozen=True, slots=True)
class WorkerRecycleRecord:
    group: str
    pid: int
    rss_mb: float
    baseline_rss_mb: float
    reason: str

class Tier1WorkerPool(Protocol):
    def sweep_idle_worker_memory(
        self, host_mem: Optional[HostMemorySnapshot] = None
    ) -> tuple[WorkerRecycleRecord, ...]: ...

# core.filesystem.vfs.scoped
class ScopedVfs:
    def write_bytes(self, uri: str, data: bytes, *, executable: Optional[bool] = None) -> None: ...
    def write_text(self, uri: str, text: str, *, encoding: str = "utf-8", executable: Optional[bool] = None) -> None: ...
    def write_bytes_through_readonly(self, uri: str, data: bytes, *, executable: Optional[bool] = None) -> None: ...
    def write_text_through_readonly(self, uri: str, text: str, *, encoding: str = "utf-8", executable: Optional[bool] = None) -> None: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：機密欄位與 `config.local://` 跨模組讀取維持 `ACCESS_DENIED` / `"[REDACTED]"`；`BOOTSTRAP_PROTOCOL_VERSION` 不符輸出清晰升級指引並以非零結束碼退出；`read_pid_rss_kb`/`read_host_memory_info` 採 fail-open（`0`/`None`）。
- **階段決策紀錄**：`[P03:DR-01]` `WorkerProcessSnapshot` 新增 `rss_mb`、`baseline_rss_mb`、`peak_rss_mb`、`recycle_count`、`last_recycle_reason` 具預設值欄位以維持完全向後相容。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-09 完整涵蓋全部 Core 2.0 審計 P0/P1 與三項結構債
- [x] **邊界防護**：EC-01 ~ EC-04 具單元與整合測試驗證
- [x] **依賴純淨**：維持 0 第三方依賴、0 `Any`、0 `ResourceWarning`
- **靈魂拷問與防護解法**：拆檔與 Domain 3 遷出後可能與既有活規格或測試 patch 路徑失配，故每個 Stage 結束立即以 `dev test core --no-check -k test_core_architecture` 與 `verify_repo_meta.py` 雙守門把關。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/_meta/sub_module_design/**` | Modify | 同步 5 份活規格與新介面 1:1 對齊 |
| **專題手冊** | `docs/` (1.x 主線) | N/A | 依 1.x 零觸碰紅線免更 |
| **設計決策** | `plans/.../sub_07/P01-05_auto.md` | Modify | 記錄全部 `[P02/P03/P04:DR-XX]` |
| **微觀註解** | 源碼檔案 Docstrings | Modify | 同步新增拆分子模組與新介面 Docstring |
| **發布日誌** | `CHANGELOG.md` | N/A | 2.0 總遷移前不觸碰 1.x 根日誌 |

- **決策定稿**：**[P04:DR-01]** 採三階段無衝突並行實作（Stage 1 結構清理 → Stage 2 拆檔與基礎 P0/P1 → Stage 3 Daemon 與 Bootstrap P0/P1），並於 `core_v2/` 實機 dogfooding 全綠後提交本地 commit。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：Gate 0 同檔友元規則調整與 9 處同檔 `WeakKeyDictionary` 清除（FR-01）
- [x] **TASK-02**：Domain 3 (`metadata/contributes`) 29 個服務定位器後門遷出與 `YscbClient` 匯入順序修復（FR-02）
- [x] **TASK-03**：`system_module.py`（6 檔）與 `factory.py`（5 檔）模組化拆分（FR-03）
- [x] **TASK-04**：Foundation/FS/Storage/Config P0+P1 修復（FR-04, FR-05, FR-07 掃描器, FR-09 基礎項）
- [x] **TASK-05**：Daemon/WorkerPool/Bootstrap/Launcher P0+P1 修復與 `WorkerMemoryHealthMonitor` 移植（FR-06, FR-07 Daemon, FR-08, FR-09 其餘項）
- [x] **TASK-06**：補齊全部新舊測試、同步活規格並於 `core_v2/` 通過全量 `dev test core --no-check` 與 `verify_repo_meta.py`

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-04 | Minor | Gate 0 禁止 `metadata/config/matrix.py` 直接讀 `os.environ`，故將 OS 語系讀取集中至 `core.foundation.proc.read_host_locale_env` 並同步 `foundation.md` | 已補齊活規格與測試 |
| TASK-06 | Minor | `core_v2/` 實機 `install core@build` 發現 64-bit Linux 禁 symlink 掛載（virtiofs/9p）下 stdlib `venv.EnvBuilder(symlinks=False)` 仍無條件建 `lib64->lib` 符號連結而失敗；於 `core/packaging/env/pool.py` 補 `_NoSymlinkEnvBuilder`（6 行純 stdlib） | 已就地修復並實機驗證安裝通過 |
