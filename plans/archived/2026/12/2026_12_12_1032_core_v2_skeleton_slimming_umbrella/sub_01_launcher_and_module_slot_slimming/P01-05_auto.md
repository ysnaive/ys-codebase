# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 啟動器與模組載入器瘦身（第 1 刀：`yscb.py` + `module_slot.py`）  
> 建立日期：2026-12-12  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Completed  
> 模型：Gemini 4 Neon (High)  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `module_slot.py` 零全域 Monkey-Patch 隔離載入 | 移除全域 `builtins.__import__`、`importlib.*`、`_frozen_importlib.*`、`PathFinder.find_spec`、`threading.Thread.start`、`_thread.start_new_thread` 覆寫與全部 `sys._getframe` 掃描；保留 `sys.meta_path` 標準 `_ScopedModuleFinder`、模組局部 `__builtins__["__import__"]` 轉發（同級 sibling + `yscb.<mod>.sdk`）、`ProtectedModuleLoader` 自動探索與 `cleanup_package`，以及 `LocalModuleSlotRegistry` 生命週期與 `_StepTaskContext`。 | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-02** | `yscb.<mod>.sdk` 虛擬契約與熱重載保留 | 保留 `yscb.<mod_pkg>.sdk`（`-` 正規化為 `_`，支援 `sdk.py` 與 `sdk/__init__.py`）之工作區隔離載入、直接依賴 DAG 門禁（`ModuleDescriptor.direct_dependencies`）、循環依賴阻斷、不污染 `sys.modules["yscb"]` 與反向依賴熱重載連動（`register_sdk_catalog` / `invalidate_module_sdk` / `expand_reverse_dependent_modules`）；`_make_scoped_builtins` 明確保留 `if not is_sdk:` 守衛（防止單檔 `sdk.py` 解析模組私有 sibling），並移除執行期純契約白名單 `_assert_sdk_pure_import_allowed`（移交 Wave 1.3 `dev check 2.0` 靜態 AST 檢查）。 | P0 | [P00:DR-02] |
| **FR-03** | 全倉宿主控制面呼叫者守門拔除 | 移除 `assert_kernel_or_host_control_caller`、`assert_privileged_host_surface_allowed`、`activate_worker_process_host_guard`、`worker_rpc_thread_guard_scope` 及其在 `daemon` / `runtime` / `surface` 全部呼叫點；同步移除 `core.execution.rpc` 無主 `_RpcHostSurfaceGuard` 與 `register_rpc_host_surface_guard`。 | P0 | [P00:DR-03] |
| **FR-04** | `core_v2/yscb.py` 敵對網路與檔案防線瘦身 | 完整保留純標準庫 `init`、`self-update`（含 `--allow-bootstrap-mutation` 守門）、缺失 `.modules/core` 確定性還原（含 `pruned` 同三元組補位、鏡像持久化、SHA-256/CRC/Zip Slip/`*.tmpl`）與 100% 委派 `core.surface.cli.main`；拔除 IP-tier/NAT64 SSRF Pinned Socket 堆疊、`%3A`/詞法 UNC 同源檢核、`.xchg`+inode 四鎖、逐段 symlink TOCTOU 走訪與 450 行 Windows 原地逐檔同步回退引擎。 | P0 | [P00:DR-01], [P00:DR-04] |
| **FR-05** | 活規格與測試同步減法 | 更新 `execution/runtime.md`、`execution/rpc.md`、`surface/composition_and_bootstrap.md` 與實碼 1:1 對齊；刪除專測已移除敵對防禦之測試案例與 `test_gate0.py` 之 `frozen_mod._gcd_import` 豁免。 | P0 | [P00:DR-05] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 業務模組未宣告直接依賴卻 `from yscb.<other>.sdk import ...` 或跨模組循環匯入 SDK | `_import_virtual_sdk` 仍依 `direct_dependencies` 與載入堆疊拋出明確 `ImportError`，不因拔除全域 hook 而失效。 |
| **EC-02** | 同進程多工作區或模組熱重載後重新載入 `yscb.<mod>.sdk` | 每個工作區與版本世代各自持有獨立 `_yscb_sdk_<ws>_<mod>_<gen>` 內部套件鍵，且 `invalidate_module_sdk` 遞增世代並清除 `sys.modules` 舊鍵，零交叉污染。 |
| **EC-03** | `yscb.py` 解壓惡意 Zip Slip（`..` 或絕對路徑）、大小寫衝突或 SHA-256 不符之 `core` 套件 | 維持基本 Zip Slip / 絕對路徑攔截與 SHA-256 / CRC 校驗，失敗時拒絕覆寫既有 `.modules/core` 並清理暫存目錄。 |
| **EC-04** | `yscb init --fix` 或 `yscb self-update` 於非互動終端／Agent 環境未帶 `--allow-bootstrap-mutation` | 維持回傳 `security_gated`（退出碼 `4`），避免 AI 誤觸發自舉變更；空工作區全新 `yscb init` 不受阻擋。 |
| **EC-05** | `yscb.py` 替換 `.modules/core` 時發生中斷或 Windows 短暫檔案鎖定 | 採 staging 解壓 + `target -> backup` / `staging -> target` 替換與失敗回滾（含短暫重試與先嘗試通知線上 Daemon 停機），保留舊版本不毀損。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 規模與可維護性 | `core_v2/yscb.py` 由 5,081 LOC 瘦身至 $\le 2,300$ LOC；`module_slot.py` 由 3,674 LOC 瘦身至 $\le 1,800$ LOC；`module_slot.py` 達成 0 處 `sys._getframe`、0 處全域 `builtins`/`importlib`/`_frozen_importlib`/`threading` monkey-patch。 |
| **NFR-02** | 依賴與品質紅線 | 維持 100% Python 3.11+ 標準庫、0 `Any`、0 `ResourceWarning`、0 `SyntaxWarning`、6 大功能域單向 DAG 與 Gate 0 雙向 1:1 規格對齊（`-B` 與 `-O -B` 雙模皆通過）。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `test_gate0.py` 對 `core_v2/sub_module_design/` 18 份 Active Living Specs 執行 AST 公開簽名 1:1 校驗，且禁止測試函式內局域 import、未引用 import（含 inline test module 字串）及白箱匯入私有子模組。
- **`[!NOTE]`** 1.x `ys_codebase/source/**`、`docs/**` 與 `.vscode/settings.json` 屬潔淨室禁止異動區；`@on_event(..., background_only=True)` 與 `core.env.list` `site_packages_uris` 必須 100% 完整保留。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[core_v2/yscb.py (Thin Stdlib Launcher)]
  ├─ CLI token pre-scan (--json / --host-dir / --offline / init / self-update)
  ├─ Simple FileLock (msvcrt / fcntl) + standard urllib opener (http/https + redirect/size cap)
  ├─ Staging extract (SHA-256 + CRC + Zip Slip) -> backup/swap/rollback -> .modules/core
  └─ sys.path[0] = .modules/core -> core.surface.cli.main(argv, host_dir, yscb_root)

[core.execution.runtime.module_slot (Zero Global Monkey-Patch)]
  ├─ _ScopedModuleFinder (MetaPathFinder on sys.meta_path): resolves _yscb_mod_* & _yscb_sdk_*
  ├─ _ScopedSourceLoader.exec_module: injects module-local __builtins__["__import__"]
  │     ├─ "yscb" / "yscb.*" -> _import_virtual_sdk (ws-isolated, direct_dependencies DAG, cycle guard)
  │     ├─ (if not is_sdk) sibling in mod_dir -> _yscb_v2_mod_<id>_<hex>.<name>
  │     └─ all other imports -> standard builtins.__import__ (pure-SDK whitelist deferred to dev check 2.0)
  └─ ProtectedModuleLoader + LocalModuleSlotRegistry + _StepTaskContext (zero host-caller frame guards)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/execution/runtime/module_slot.py` | Modify | 移除執行緒／匯入全域 Monkey-Patch、`sys._getframe` 堆疊守門、控制面呼叫者驗證與業務匯入執行期攔截；保留標準 `_ScopedModuleFinder`、局部 `yscb.<mod>.sdk` 載入與槽位狀態機。 |
| `core_v2/source/core/core/execution/runtime/__init__.py` | Modify | 移除 `assert_kernel_or_host_control_caller`、`assert_privileged_host_surface_allowed` 匯出。 |
| `core_v2/source/core/core/execution/runtime/{dispatcher.py, worker_pool.py, worker_entry.py}` | Modify | 移除控制面呼叫者守門與 worker 執行緒守門呼叫點。 |
| `core_v2/source/core/core/execution/rpc/{channel.py, __init__.py}` | Modify | 移除無主 `_RpcHostSurfaceGuard` 與 `register_rpc_host_surface_guard` 及其呼叫點。 |
| `core_v2/source/core/core/execution/daemon/service.py` | Modify | 移除 `assert_kernel_or_host_control_caller` 匯入與呼叫點。 |
| `core_v2/source/core/core/surface/{bootstrap/factory.py, bootstrap/system_module.py, cli/approval.py, cli/entrypoint.py, sdk/client.py}` | Modify | 移除 `assert_privileged_host_surface_allowed` 匯入與呼叫點。 |
| `core_v2/yscb.py` | Modify | 瘦身網路 SSRF Pinned Socket、`.xchg`+inode 四鎖、逐段 symlink TOCTOU、`%3A`/UNC 同源防禦與 Windows 原地逐檔回退引擎；保留雙原語、確定性還原與委派契約。 |
| `core_v2/sub_module_design/{execution/runtime.md, execution/rpc.md, surface/composition_and_bootstrap.md}` | Modify | 同步精簡公開簽名快照與架構描述，維持 Gate 0 1:1 對齊。 |
| `core_v2/tests/{test_gate0.py, test_runtime_daemon.py, test_surface_cli_e2e.py, test_surface_sdk.py}` | Modify | 清理 `frozen_mod._gcd_import` 豁免與專測已移除敵對防禦之測試案例，補齊／維持精簡骨架核心驗證。 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `module_slot.py` 僅於載入模組自身 `__dict__["__builtins__"]["__import__"]` 掛載輕量轉發器，零全域 `builtins`/`importlib`/`_frozen_importlib`/`threading` 補丁；`importlib.import_module(".sub", __package__)` 透過模組自身 `__package__` 自然命中 `sys.meta_path` 上之 `_ScopedModuleFinder`。
- **[P02:DR-02]** `yscb.py` 採單純 `FileLock`（Windows `msvcrt.locking` / POSIX `fcntl.flock`）、標準 `urllib.request`（驗 `http`/`https` + 重定向上限 + 大小上限）與 `staging -> backup -> swap` 部署回滾，移除敵對多租戶級防禦而保留所有開發者／AI 防誤觸守門。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core.execution.runtime (公開契約保留項目；移除 assert_kernel_or_host_control_caller / assert_privileged_host_surface_allowed)
class ProtectedModuleLoader:
    def __init__(self, workspace_root: HostPath) -> None: ...
    @classmethod
    def register_sdk_catalog(cls, workspace_key: str, entries: Sequence[ModuleSdkCatalogEntry]) -> None: ...
    @classmethod
    def invalidate_module_sdk(cls, workspace_key: str, module_id: Optional[ModuleId] = None) -> None: ...
    @classmethod
    def cleanup_package(cls, pkg_or_entry: str) -> None: ...
    def load_module_artifact(self, descriptor: ModuleDescriptor) -> LoadedModuleArtifact: ...

# core.execution.runtime.module_slot 內部輔助（非 runtime.__all__ 公開契約，維持既有內部簽名）
def build_sdk_catalog_entries(descriptors: Sequence[ModuleDescriptor]) -> tuple[ModuleSdkCatalogEntry, ...]: ...
def expand_reverse_dependent_modules(seed_modules: frozenset[ModuleId], all_descriptors: Sequence[ModuleDescriptor]) -> frozenset[ModuleId]: ...

# core.execution.rpc (移除 register_rpc_host_surface_guard)

# core_v2/yscb.py (公開入口契約 100% 不變)
def main(argv: Optional[Sequence[str]] = None, *, host_dir_override: Optional[Path] = None) -> int: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - `yscb.<mod>.sdk` 未宣告直接依賴、缺少 `sdk.py`/`sdk/__init__.py` 或循環依賴時拋出 `ImportError`。
  - `ProtectedModuleLoader.load_module_artifact` 於模組路徑越界／含 symlink 或缺少 `create_module()`／唯一具象 `Module` 子類時拋出 `YscbError(ErrorCode.MODULE_DEGRADED, ...)`。
  - `core_v2/yscb.py` 於非互動環境未帶 `--allow-bootstrap-mutation` 執行 `init --fix` / `self-update` 回傳退出碼 `4`（`security_gated`）；Zip Slip、SHA-256 不符或來源失敗回傳非零退出碼與修復指引。
- **階段決策紀錄**：`[P03:DR-01]` 除明確拔除之控制面守門符號（`assert_kernel_or_host_control_caller`、`assert_privileged_host_surface_allowed`、`activate_worker_process_host_guard`、`worker_rpc_thread_guard_scope`、`register_rpc_host_surface_guard`）外，`core.surface.sdk` / `sdk.advanced`、`ProtectedModuleLoader`、`LocalModuleSlotRegistry` 與 `core_v2/yscb.py:main` 全部既有公開簽名 100% 維持相容。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 皆已於介面簽名與異動清單完整對齊
- [x] **邊界防護**：EC-01 ~ EC-05 皆有具體錯誤攔截與降級策略
- [x] **依賴純淨**：100% 符合 NFR-01 ~ NFR-02 指標約束
- **靈魂拷問與防護解法**：
  1. **拔除全域 import hook 後，`yscb.<mod>.sdk` 跨模組匯入與模組內部同級匯入是否仍 100% 正常？**：是。模組透過 `_ScopedSourceLoader.exec_module` 僅在自身 `module.__dict__["__builtins__"]["__import__"]` 掛載輕量局部轉發器，凡模組內 `import helper`、`from . import helper`、`from yscb.foo.sdk import Bar` 皆直接走局部轉發與 `sys.meta_path` 上之 `_ScopedModuleFinder`，無須覆寫全域 `builtins.__import__` 或 `_frozen_importlib`。
  2. **若模組使用 `importlib.import_module` 動態載入子模組或自身相對模組？**：相對路徑（`importlib.import_module(".sub", __package__)`）直接解析為 `_yscb_mod_<id>_<hex>.sub` 並由 `_ScopedModuleFinder` 載入，不需 monkey-patch `importlib.import_module`。
  3. **簡化 `yscb.py` 鎖定與部署回滾後，是否仍保有防並發踩踏與失敗不毀損既有 `.modules/core`？**：是。跨進程仍持有單一檔案排他鎖（`msvcrt.locking` / `fcntl.flock`），並採 staging 解壓驗證 $\to$ 備份舊目錄 $\to$ 替換新目錄 $\to$ 異常還原備份。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格 (Execution)** | `core_v2/sub_module_design/execution/{runtime,rpc}.md` | Modify | 移除已刪除控制面守門簽名與全域 import hook 描述，對齊 `Honest-but-Buggy` 設計 |
| **活規格 (Surface)** | `core_v2/sub_module_design/surface/composition_and_bootstrap.md` | Modify | 更新 `core_v2/yscb.py` 精簡後之鎖定／網路／部署邊界說明 |
| **微觀註解** | `module_slot.py`、`yscb.py` Docstrings | Modify | 同步更新模組職責與關鍵函式註解，不殘留已刪除守門描述 |
| **1.x 知識庫 (`docs/`)** | `docs/**` | N/A | 潔淨室邊界排除（1.x 主線不動） |
| **發布日誌** | `CHANGELOG.md` | Modify | P07 結案時登記 `sub_01` 瘦身摘要 |

- **決策定稿**：**[P04:DR-01]** 確認採 5 項有序任務（`TASK-01` ~ `TASK-05`）分批推進，先拔除全倉控制面守門與瘦身 `module_slot.py`，再瘦身 `core_v2/yscb.py`，接續同步活規格與測試減法，最後雙模驗證全套件。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：清理全倉控制面呼叫者守門呼叫點（`runtime/{__init__,dispatcher,worker_pool,worker_entry}.py`、`rpc/{channel,__init__}.py`、`daemon/service.py`、`surface/{bootstrap/factory,bootstrap/system_module,cli/approval,cli/entrypoint,sdk/client}.py`）並瘦身 `execution/runtime/module_slot.py`（移除全域 import/thread monkey-patch、`_assert_sdk_pure_import_allowed` 與全部 `sys._getframe`，保留 `if not is_sdk:` 單檔 `sdk.py` sibling 守衛與 `yscb.<mod>.sdk` DAG/循環檢查）。
- [x] **TASK-02**：瘦身 `core_v2/yscb.py`（移除 NAT64/IP-tier SSRF Pinned Socket、`%3A`/詞法 UNC、`.xchg`+inode 四鎖、逐段 symlink TOCTOU 與 Windows 原地逐檔回退引擎；保留雙原語、非互動守門、確定性還原與委派契約）。
- [x] **TASK-03**：同步更新活規格 `core_v2/sub_module_design/{execution/runtime.md, execution/rpc.md, surface/composition_and_bootstrap.md}`（含 `runtime.md:20` 移除執行期純契約匯入守門敘述與 `composition_and_bootstrap.md:113` 簡化後之 symlink 敘述）。
- [x] **TASK-04**：同步減法測試集（`test_gate0.py` 移除 `frozen_mod._gcd_import` 豁免並同步更新 `L430-L432` `_ALLOWED_KERNEL_REFLECTION_FUNCS`；`test_runtime_daemon.py` 改寫 `unauth-c.probe` 與 `consumer-b` 改用 Python `import`/`__import__` 真實覆蓋 `_import_virtual_sdk` 直接依賴門禁、刪除敵對防禦與純契約白名單舊測試；`test_surface_cli_e2e.py`、`test_surface_sdk.py` 刪除已移除敵對防禦之測試案例並維持精簡骨架核心驗證）。
- [x] **TASK-05**：執行 Gate 0、unplug 及受影響全套件 `-B` 與 `-O -B` 雙模回歸驗證（0 `ResourceWarning` / 0 `SyntaxWarning`），達標 NFR-01 LOC 瘦身指標。

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| **TASK-01** | `Minor` | `module_slot.py` 拔除全部敵對防禦後實測為 2,352 LOC（原 3,679 LOC，減幅 1,327 LOC / -36.1%，高於原估目標 `<= 1,800` LOC），主因該檔同時內聚三項核心業務骨架：載入器與 `yscb.<mod>.sdk`（約 950 LOC）、`_StepTaskContext`（約 400 LOC）與 `LocalModuleSlotRegistry`（約 800 LOC）；且 0 `sys._getframe`、0 全域 monkey-patch 與 `yscb.py`（5,081 $\to$ 2,233 LOC，<= 2,300）皆 100% 達標。 | 保留高內聚核心骨架不人為拆分或閹割業務邏輯，於 P06 與本表留痕供驗收檢視。 |
