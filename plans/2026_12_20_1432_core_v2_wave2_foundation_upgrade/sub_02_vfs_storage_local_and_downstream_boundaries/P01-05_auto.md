# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Core 2.0 `storage.local://` 跨模組唯讀、同倉唯讀邊界對齊與下游契約補強 (`sub_02`)
> 建立日期：2026-12-20
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade
> 狀態：Completed
> 模型：Unknown

> 依據 P00：[P00_discuss.md](./P00_discuss.md)
> 模板版本：v1.0

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `ScopedVfs` 方案 I 同倉唯讀與 `storage.local` 放寬 | 收斂 `_MODULE_READ_ISOLATED_SCHEMES = frozenset({"config.local"})`；移除 `allow_storage_local_root` 特例；同倉非 `core` 讀取/列舉/探測/`resolve_caller_uri` 僅封鎖機密（`config.local://` 他模組與根、`yscb.config.local.json`、`yscb://.temp`/`.staging_*`/`.tmp_*`）與 4 純內核目錄（`yscb`/`yscb.venv`/`snapshot`/`module.mirror`，涵蓋掛載採最深層有效判定避免共址誤殺 `yscb.host`/`project`），放行 `storage.local`/`cache`/`yscb.host`（機密檔除外）/`module` 及自訂別名；所有寫入隔離 100% 不變 | P0 | [P00:DR-01] |
| **FR-02** | `core.uri.*` 檢視與 `core.space.*` 同倉可見度對齊 | `_verify_uri_inspection_access` 與 `core.uri.{list,check}` 對同倉非 `core` 採與 FR-01 一致之最小黑名單（允許檢視他模組 `storage.local`/`cache`/`yscb.host` 非機密檔/`module` 與別名協議，跨倉維持原封鎖）；同步對齊 `_spec_has_private_foreign_entries`、`_scrub_space_spec_for_caller`、`_filter_caller_diff_batch`、`_is_space_file_visible_to_caller` 與 `is_control_plane_reserved_path` (`allow_any_module_storage=True` 支援 2 段有效模組根)；別名寫他模組 `storage.local` 維持拋 `ACCESS_DENIED` | P0 | [P00:DR-01], [P00:DR-02], [P00:DR-03] |
| **FR-03** | 同倉跨模組已脫敏 2x2 組態唯讀 | 放寬 `_verify_config_read_access` 允許同工作區非 `core` 模組透過 `core.config.{list,get,inspect}` 唯讀查詢他模組已脫敏（`secret_field` 遮蔽）組態；跨工作區與所有寫入維持封鎖 | P0 | [P00:DR-04] |
| **FR-04** | `uri_schemes.config_binding` 支援 `SemanticUri` | `extract_validated_uri_schemes` 遇綁定值含 `"://"` 時走 `SemanticUri.parse` + `ctb_check_contributed_target_uri` + `bind_module` 填入 `target_uri`；維持 `!undefined` 與非 `core` 安全邊界 | P1 | [P00:DR-05] |
| **FR-05** | `ReadonlyPolicy` POSIX 保留 `+x` 位元 | 非 Windows 鎖定採 `(st.st_mode & 0o777) & ~0o222`（`0o755->0o555`, `0o644->0o444`），解鎖採 `(st.st_mode & 0o777) | 0o200`（`0o555->0o755`, `0o444->0o644`），冪等保留可執行位元 | P1 | [P00:DR-05] |
| **FR-06** | `core.tasks.list` (`TaskExposure.SDK_ONLY`) | 於 `system_module.py` 註冊唯讀 `core.tasks.list`（省略 `cli=` 即 `TaskExposure.SDK_ONLY`、`SecurityTier.SAFE`、`DispatchMode.HYBRID`），復用 `SystemKernelPort.list_route_specs()`，支援可選 `module_id` 過濾並按 `task_id` 排序，回傳當前工作區已註冊任務元資料（含 `core`、已安裝模組、`InMemoryModule` 及 `internal_trigger`）；零新增 CLI 指令 | P1 | [P00:DR-06] |
| **FR-07** | 活規格 1:1 同步與子系統測試歸戶 | 同步 `vfs.md`、`composition_and_bootstrap.md` 與 `bootstrap/__init__.py.__all__`；更新既有受方案 I / D3 / G-01 影響之 `test_vfs_storage_space.py` 與 `_cli_e2e_suite.py` 斷言（改以 `config.local` / 4 內核目錄 / 跨倉守衛）並補齊 FR-01~FR-06 正負測試 | P0 | [P00:DR-01~06] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 非 `core` 讀取 `config.local://<other>/...`、列舉 `config.local://` 根、或讀取 `yscb.host://yscb.config.local.json`（含經由覆蓋掛載或自訂別名間接指向） | 一律拋 `YscbError(ErrorCode.ACCESS_DENIED)`；`iter_entries` / `glob` 過濾不可見 |
| **EC-02** | 非 `core` 讀取 4 個純內核實作目錄（`yscb://`、`yscb.venv://`、`snapshot://`、`module.mirror://`）或 `yscb://.temp`/`.staging_*`/`.tmp_*` | `ScopedVfs` 讀取/列舉與 `core.uri.*` 檢視皆拋 `YscbError(ErrorCode.ACCESS_DENIED)` |
| **EC-03** | 非 `core` 寫入他模組 `storage.local://`、寫入指向他模組 `storage.local` 之自訂別名（如 `standard://`）、或寫入 `yscb.host://` / `module://` | 一律維持拋 `YscbError(ErrorCode.ACCESS_DENIED)`，不因唯讀放寬而放行任何寫入 |
| **EC-04** | 跨工作區 RPC 呼叫 `core.config.{get,list,inspect}`、`core.uri.{list,resolve,to_uri,check}` 或 `core.space.*` | 維持既有嚴格跨倉封鎖：僅允許讀 `core` 公開組態，禁止檢視他模組 `storage.local`/`cache`/`yscb.host`/`module` 與控制面路徑 |
| **EC-05** | 非 `core` 透過 `config_binding` 綁定指向他模組 `storage.local://other/...` 或 `config.local://...` 之 `SemanticUri` | `ctb_check_contributed_target_uri` 拒絕並 `continue` 丟棄該無效綁定，防止別名搶註或越權綁定 |
| **EC-06** | `config_binding` 綁定值為空字串 / `!undefined`，或非法語法之 `SemanticUri` | 空字串 / `!undefined` 維持產出未綁定 `ValidatedUriSchemeSpec(target_uri=None, target_path=None)` 以保留 `URI_UNDEFINED` 提示；非法語法之 `SemanticUri` 比照 `target_uri` 分支 `continue` 丟棄 |
| **EC-07** | 對非可執行檔（`0o644`）與可執行檔（`0o755`）反覆執行 `lock_file` / `unlock_file`，或傳入 symlink / 缺檔 | 反覆鎖定/解鎖冪等保留原 `+x` 狀態；symlink 維持拋 `ACCESS_DENIED`；缺檔回傳 `False` |
| **EC-08** | 透過 CLI 嘗試呼叫 `yscb core tasks list` 或傳入非法 `module_id` 給 `core.tasks.list` | CLI 因 `TaskExposure.SDK_ONLY` 無法探索或路由（零 CLI 暴露）；非法 `module_id` 拋 `CODEC_VALIDATION_FAILED` |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 依賴與門面鎖定 | 維持 Gate 0 六大功能域單向 DAG 白名單、`core.surface.sdk` 57 符號鎖與 `sdk.advanced` 38 符號鎖零異動；零 `typing.Any`/`print`/`assert`/未用 import |
| **NFR-02** | 專案衛生與相容性 | 生產碼註解/Docstring 嚴禁含票號（`FR-XX`/`REV-XX`/`G-01`）；Python 3.11+ 相容；18 份 Core 活規格 1:1 AST 校驗 0 漂移；1.x 主線零觸碰 |
| **NFR-03** | 資源與安全品質 | `python3 -O -B -W error::ResourceWarning` 下 0 `ResourceWarning` / 0 `SyntaxWarning`；`secret_field` 遮蔽與 `config.local` 讀寫雙禁 100% 維持 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!CAUTION]` `is_control_plane_reserved_path` 共用邊界**：`workspace_builtins.py` 之 `is_control_plane_reserved_path` 同時用於 Space/Contributes 遮蔽，將 `yscb.py` 與 `.modules` 視為控制面；因此 `_verify_uri_inspection_access` 對同倉唯讀檢視不可粗暴套用該函式攔截 `yscb.host://yscb.py` 或 `module://`，須另以精確讀黑名單檢查 `config.local`、`yscb.config.local.json`、`.git`、`.temp`/`.staging_*`/`.tmp_*` 與 4 純內核目錄。
- **`[!CAUTION]` `ScopedVfs` 涵蓋掛載（covering mounts）共址陷阱**：當 `yscb.host` 與 `project` 或 `yscb` 共址時，`iter_covering_mounts` 會同時回傳多層掛載；實作讀取黑名單檢查時必須區分「檔案本身是否位於 4 純內核目錄或 `yscb.config.local.json`」，不可因 `yscb://` 為外層父目錄而誤殺其內部合法的 `storage.local://`、`cache://`、`storage://` 或 `module://`（對齊 `_compute_effective_covering_schemes` 最深層語意）。
- **`[!NOTE]` `verify_repo_meta.py` 5 份未追蹤 `aw_*.md`**：本子計畫不處理 `aw_*.md` 之 `_DRAFT_SPECS` 登記（歸 `sub_04`），驗證 18 份 Core 活規格 1:1 AST 時維持與 `sub_01` 相同驗證口徑。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
[Same-Workspace Module Caller]
   |-- VFS Read/Stat/List/Glob --> ScopedVfs._check_scheme_read_error()
   |      |-- Deny: config.local (other/root), yscb.config.local.json,
   |      |         .temp/.staging_*/.tmp_*, 4 kernel-only dirs (yscb root/venv/snapshot/mirror)
   |      +-- Allow (RO): storage.local, cache, yscb.host (non-secret), module, custom aliases
   |      +-- Write Gate (unchanged): _KERNEL_ONLY_SCHEMES & _MODULE_ISOLATED_SCHEMES -> ACCESS_DENIED
   |-- VFS Lock/Unlock ----------> ReadonlyPolicy._set_file_readonly_verified_locked()
   |      +-- POSIX: preserve +x ((mode & 0o777) & ~0o222 / | 0o200)
   |-- Contributes UriSchemes ---> surface_helpers.extract_validated_uri_schemes()
   |      +-- config_binding value contains "://" -> SemanticUri.parse + ctb_check + bind_module
   |-- SDK System Tasks ---------> system_module.py
          |-- core.config.{list,get,inspect} -> same-ws redacted cross-module RO allowed
          |-- core.uri.{list,resolve,to_uri,check} -> Scheme I read-inspection deny-list aligned
          |-- core.space.*                   -> same-ws storage/storage.local/cache RO visible
          +-- core.tasks.list (SDK_ONLY)     -> read-only snapshot via kernel.list_route_specs()
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/filesystem/vfs/scoped.py` | Modify | 收斂 `_MODULE_READ_ISOLATED_SCHEMES` 僅留 `config.local`；移除 `allow_storage_local_root`；實作方案 I 兩層讀取黑名單（直接入口 + 涵蓋掛載共址安全判定）；同步對齊 `_select_deepest_allowed_mounts` 與 `resolve_caller_uri` |
| `core_v2/source/core/core/filesystem/vfs/readonly.py` | Modify | 非 Windows 鎖定/解鎖保留既有 `+x` 位元（`& ~0o222` / `| 0o200`）並更新 `lock_file`/`unlock_file` Docstring |
| `core_v2/source/core/core/metadata/contributes/surface_helpers.py` | Modify | `extract_validated_uri_schemes` 之 `config_binding` 支援 `SemanticUri` 目標值（含 `owner=="core"` `@/` 綁定與 `ctb_check_contributed_target_uri` 校驗） |
| `core_v2/source/core/core/metadata/contributes/workspace_builtins.py` | Modify | `is_control_plane_reserved_path` 於 `allow_any_module_storage=True` 放寬為 `len(norm_segs) >= 2`（仍檢保留二級段與 `ModuleId`），支援 2 段模組儲存根目錄 |
| `core_v2/source/core/core/surface/bootstrap/system_module.py` | Modify | 對齊 `_verify_config_read_access`、`_verify_uri_inspection_access`、`uri_list`/`uri_check`、`_spec_has_private_foreign_entries`/`_scrub_space_spec_for_caller`/`_filter_caller_diff_batch`/`_is_space_file_visible_to_caller`，並新增 `TasksListInput` 與 `core.tasks.list` (`TaskExposure.SDK_ONLY`) |
| `core_v2/source/core/core/surface/bootstrap/__init__.py` | Modify | 匯出 `TasksListInput` 至 `__all__`（1:1 對齊活規格） |
| `core_v2/sub_module_design/filesystem/vfs.md` | Modify | 1:1 同步 `ScopedVfs` 方案 I 讀取黑名單與 `ReadonlyPolicy` POSIX `+x` 契約 |
| `core_v2/sub_module_design/surface/composition_and_bootstrap.md` | Modify | 1:1 同步 `TasksListInput`、`CoreSystemModule` / `tasks_list` 方法與 `core.tasks.list` 契約 |
| `core_v2/source/core/tests/test_vfs_storage_space.py` | Modify | 更新 `storage.local`/`yscb://`/`module://` 舊斷言改以 `config.local` 與 4 純內核目錄守衛，並補齊方案 I 唯讀/寫入阻斷、共址不誤殺與 `ReadonlyPolicy` `+x` 測試 |
| `core_v2/source/core/tests/test_metadata_packaging.py` | Modify | 新增 `uri_schemes.config_binding` 支援 `SemanticUri`（含正向、空值/`!undefined` 與越權阻斷）測試 |
| `core_v2/source/core/tests/_cli_e2e_suite.py` | Modify | 更新受 `G-01`/方案 I/D3 影響之既有控制面測試並補齊 `core.config` 脫敏跨模組讀、`core.uri.*`、`core.space.*` 與 `core.tasks.list` 測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01] 讀寫權限常數分離與兩層共址安全讀取判定**：在 `scoped.py` 保持 `_KERNEL_ONLY_SCHEMES` 與 `_MODULE_ISOLATED_SCHEMES` 作為寫入與授權的完整防線不動，另定義 `_KERNEL_READ_DENIED_SCHEMES = frozenset({"yscb", "yscb.venv", "snapshot", "module.mirror"})` 與 `_HOST_SECRET_FILENAMES = frozenset({"yscb.config.local.json"})`。`_check_scheme_read_error` 採兩層判定：① 直接入口（`bound` 或 `route.terminal_uri`）命中 `_KERNEL_READ_DENIED_SCHEMES`、`config.local` 他模組/根、`yscb.host` 機密檔或 `yscb` 暫存區一律拒絕；② 涵蓋掛載必攔 `config.local`、機密檔、暫存區與最深層命中 `{"yscb.venv", "snapshot", "module.mirror"}`，針對 `"yscb"` 僅於 `deepest_schs == frozenset({"yscb"})` 時攔截，避免共址工作區誤殺 `yscb.host://yscb.py` 或 `project://`。同步對齊 `_select_deepest_allowed_mounts` 與 `resolve_caller_uri`。
- **[P02:DR-02] `core.uri.*` 與 `core.space.*` 四處上游管線同構對齊**：`system_module.py` 定義 `_SAME_WS_DENIED_URI_SCHEMES`（`config.local`, `yscb`, `yscb.venv`, `yscb.mirror`, `yscb.snapshots`, `module.mirror`, `snapshot`）套用於 `_verify_uri_inspection_access`、`uri_list` 與 `uri_check`（跨倉維持原 `_PRIVATE_INTERNAL_URI_SCHEMES | {"storage.local", "cache"}`）；同步放寬 `_spec_has_private_foreign_entries`、`_scrub_space_spec_for_caller`、`_filter_caller_diff_batch`、`_is_space_file_visible_to_caller` 及 `workspace_builtins.py` `is_control_plane_reserved_path(..., allow_any_module_storage=True)` 之 2 段有效模組根。
- **[P02:DR-03] `core.tasks.list` 零新介面複用**：直接複用既有 `SystemKernelPort.list_route_specs()`（零擴充 `SystemKernelPort` 與零新增跨域匯入），省略 `@task(..., cli=...)` 自動成為 `TaskExposure.SDK_ONLY`，依 `task_id.value` 穩定排序，並同步登錄 `TasksListInput` 與 `tasks_list` 至 `bootstrap/__init__.py.__all__` 與 `composition_and_bootstrap.md`。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# core/filesystem/vfs/scoped.py (內部常數與輔助收斂；ScopedVfs 公開簽名 0 變更)
_MODULE_READ_ISOLATED_SCHEMES: Final[frozenset[str]] = frozenset({"config.local"})
_KERNEL_READ_DENIED_SCHEMES: Final[frozenset[str]] = frozenset(
    {"yscb", "yscb.venv", "snapshot", "module.mirror"}
)
_HOST_SECRET_FILENAMES: Final[frozenset[str]] = frozenset({"yscb.config.local.json"})

def _is_foreign_read_isolated_uri(
    cfg: _VfsScopeConfig,
    candidate_uri: SemanticUri,
) -> bool: ...

def _check_scheme_read_error(
    cfg: _VfsScopeConfig,
    bound: SemanticUri,
    route: VfsMountRouteInfo,
) -> Optional[ErrorCode]: ...

def _assert_scheme_read_allowed(
    cfg: _VfsScopeConfig,
    bound: SemanticUri,
    route: VfsMountRouteInfo,
) -> None: ...

# core/filesystem/vfs/readonly.py (簽名 0 變更；POSIX 內部模式計算保留 +x 位元)
class ReadonlyPolicy:
    def _set_file_readonly_verified_locked(
        self,
        path: HostPath,
        raw_p: str,
        *,
        readonly: bool,
        pre_stat: Optional[os.stat_result] = None,
    ) -> bool: ...

# core/metadata/contributes/surface_helpers.py (簽名 0 變更；config_binding 新增 SemanticUri 分支)
def extract_validated_uri_schemes(
    host_dir: HostPath,
    cfg_store: ConfigStore,
    core_agg: AggregatedContributes,
) -> tuple[ValidatedUriSchemeSpec, ...]: ...

# core/metadata/contributes/workspace_builtins.py (簽名 0 變更；allow_any_module_storage 放寬至 2 段有效模組根)
def is_control_plane_reserved_path(
    hp: HostPath,
    *,
    yscb_root: HostPath,
    host_dir: HostPath,
    project_root: Optional[HostPath],
    project_root_disabled: bool = False,
    owner: Optional[str] = None,
    allow_any_module_storage: bool = False,
    authorized_schemes: frozenset[str] = frozenset(),
) -> bool: ...

# core/surface/bootstrap/system_module.py & __init__.py (新增 SDK_ONLY 任務契約；既有系統任務簽名 0 變更)
@dataclass(frozen=True, slots=True)
class TasksListInput:
    module_id: Optional[str] = None

# 註冊於 CoreSystemModule（省略 cli= 自動為 TaskExposure.SDK_ONLY）：
# @task(name="core.tasks.list", summary=..., dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
# def tasks_list(self, req: TasksListInput, ctx: TaskContext) -> JsonObject: ...
# 回傳 JSON-safe JsonObject（依 task_id 排序，含 core / 已安裝模組 / InMemoryModule / internal_trigger）:
# {
#   "module_id": Optional[str],
#   "count": int,
#   "tasks": list[{
#       "task_id": str,
#       "module_id": str,
#       "cli_path": list[str],
#       "exposure": str,
#       "security": str,
#       "summary": str,
#   }],
# }
```

- **錯誤與例外契約 (Error & Exception Contracts)**：
  - 非 `core` 讀取 `config.local://`（他模組或根）、`yscb.config.local.json`、`.temp`/`.staging_*`/`.tmp_*` 或 4 純內核目錄 $\to$ `YscbError(ErrorCode.ACCESS_DENIED)`。
  - 非 `core` 寫入他模組 `storage.local://`、經由別名寫入他模組 `storage.local://`、或寫入 `yscb.host://`/`module://` $\to$ `YscbError(ErrorCode.ACCESS_DENIED)`。
  - `core.tasks.list` 傳入非法 `module_id` 字串 $\to$ `YscbError(ErrorCode.CODEC_VALIDATION_FAILED)`；跨工作區呼叫維持允許唯讀或依既定 RPC 契約（純元資料無敏感資料）。
- **階段決策紀錄**：`[P03:DR-01]` 既有公開類別與函式簽名零破壞；唯一新增任務 `core.tasks.list` 以 `TaskExposure.SDK_ONLY` 隔離於 CLI 之外，`core.surface.sdk`（57 符號）與 `sdk.advanced`（38 符號）鎖定不動。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-07 與 `[P00:DR-01~06]` 皆已於介面簽名與檔案清單完整對齊。
- [x] **邊界防護**：EC-01 ~ EC-08 均具明確錯誤碼攔截與正負測試規劃。
- [x] **依賴純淨**：零新增跨域匯入、零 `Any`/`print`/`assert`、嚴守 Gate 0 DAG 白名單與 SDK 符號鎖。
- **靈魂拷問與防護解法**：
  1. *共址工作區中 `yscb://` 為 `storage.local://`、`cache://`、`module://` 之外層父目錄，直接封鎖涵蓋掛載中的 `yscb://` 是否會誤殺合法讀取？* $\to$ 解法：於 `_check_scheme_read_error` 複用 `_compute_effective_covering_schemes` 最深層有效掛載語意，僅當最深層命中 `_KERNEL_READ_DENIED_SCHEMES`（或任一層命中 `config.local` / `yscb.config.local.json` / `.temp`）才拒絕；同時針對 `yscb://storage.local/...` 直接以 `yscb://` 語意訪問時仍攔截（必須經由 `storage.local://` 等合法公開協議存取）。
  2. *`core.config.get` / `list` / `inspect` 放寬同倉跨模組讀後，是否會外洩 `secret_field`？* $\to$ 解法：核實 `core.config.{list,get,inspect}` 全面走 `ConfigStore.get_module_redacted_dict` / 遮蔽輸出，不接觸 `config.local` 原檔，並以負向測試驗證 `secret_field` 仍回傳遮蔽標記。
  3. *`uri_schemes.config_binding` 綁定 `SemanticUri` 時，若該組態值來自專案追蹤 `config/<mod>.json` 而非 `config.local`，是否應允許？* $\to$ 解法：`SemanticUri` 目標不像任意 OS 路徑會逃逸出工作區，而是由 `ctb_check_contributed_target_uri(target_uri, owner)` 統一把關所有權與合法協議（例如允許 `storage.local://@/published/standards` 或 `project://docs`，拒絕 `config.local://`、`yscb://` 與他模組 `storage.local://`），因此不應誤受 OS 路徑之 `in_explicit_proj` 限制。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格 (Core 2.0)** | `core_v2/sub_module_design/filesystem/vfs.md` | Modify | 同步 `ScopedVfs` 方案 I 讀取黑名單與 `ReadonlyPolicy` POSIX `+x` 保留契約 |
| **活規格 (Core 2.0)** | `core_v2/sub_module_design/surface/composition_and_bootstrap.md` | Modify | 必填 1:1 同步 `TasksListInput`、`tasks_list` 方法簽名與 `core.tasks.list` 契約 |
| **1.x 知識庫 (`docs/`)** | `docs/**` | N/A | 1.x 主線零觸碰（嚴格遵循傘計畫邊界） |
| **微觀註解** | `scoped.py`, `readonly.py`, `surface_helpers.py`, `system_module.py` | Modify | 同步更新受影響方法 Docstrings，零票號字樣 |
| **發布日誌** | `CHANGELOG.md` | N/A | 留待傘計畫收尾或 P07 視需要處理 |

- **決策定稿**：**[P04:DR-01]** 採方案 I 最小讀黑名單 + 讀寫常數分離 + `core.tasks.list` (`SDK_ONLY`) 落地，全數變更鎖定於 `core_v2/source/core/` 與 `core_v2/sub_module_design/`。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `scoped.py` 方案 I 兩層同倉唯讀黑名單（含共址安全判定與 `_select_deepest_allowed_mounts`/`resolve_caller_uri` 對齊，移除 `allow_storage_local_root`，維持寫入隔離不變）與 `readonly.py` POSIX `+x` 位元保留及 Docstring 更新
- [x] **TASK-02**：實作 `surface_helpers.py` `uri_schemes.config_binding` 支援 `SemanticUri`（含 `owner=="core"` `@/` 綁定、空值/`!undefined` 保留未綁定、越權 `continue` 丟棄）與 `workspace_builtins.py` 2 段有效模組根支援
- [x] **TASK-03**：實作 `system_module.py` 同倉跨模組脫敏組態讀（`G-01`）、方案 I `_verify_uri_inspection_access` / `uri_list` / `uri_check`、`core.space.*` 四處同倉可見度對齊，以及 `TasksListInput` + `core.tasks.list`（`TaskExposure.SDK_ONLY`）與 `bootstrap/__init__.py.__all__` 匯出
- [x] **TASK-04**：更新受影響之既有 `test_vfs_storage_space.py` 與 `_cli_e2e_suite.py` 斷言並補齊 FR-01~FR-06 與 EC-01~EC-08 正負自動化測試（歸戶至既有子系統測試檔）
- [x] **TASK-DOC**：1:1 同步更新 `vfs.md`、`composition_and_bootstrap.md` 與源碼微觀 Docstrings，通過 18 份 Core 活規格 1:1 AST 校驗與目標／回歸測試

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | Pre-UX 盲審檢出非共址 `yscb_root` 頂層檔攔截若用靜態目錄白名單會漏列 `.build` 與自訂掛載；改以 `_has_deeper_allowed_mount_under_yscb` 動態覆蓋掛載判定，並新增 `_is_host_secret_uri` 統一四處機密檔攔截 | 已實作、補測並經 Pre-UX 複驗 `REVIEW_STATUS: PASSED` |
