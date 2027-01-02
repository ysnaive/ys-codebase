# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)

> **建立日期**：2027-01-02  
> **上游討論**：[batch_blueprint.md](../batch_blueprint.md)（消費既有審計 SSOT：[R01_core_foundation_meta.md](../R01_core_foundation_meta.md) 與 [R02_core_filesystem.md](../R02_core_filesystem.md)）  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | 宣告式 CLI 脫敏規則與保底防護 | 於 `CliRedactionFlagSpec` 引入 `ConditionalValueRedactionRule` 取代硬編碼 `core.config.set` / `config set` 掃描，預編譯旗標 Regex 並收斂重複掃描骨架；`FlightLogRouter.__init__` 接受選填 `redaction_spec`，且未注入時預設保留 `config.set` / `config set` `--value` 脫敏保底。 | DR-01 | P0 |
| **FR-02** | `primitives.py` 四正交軸拆分與跨域 SSOT 定錨 | 將 `core/foundation/primitives.py` 拆分為 `primitives.py`、`env_policy.py`、`json_strict.py`、`glob_matcher.py`，經 `core/foundation/__init__.py` `_LAZY_EXPORTS` 公開；定錨 `HOST_CONTROL_FILENAMES` 於 `primitives.py` 與 `now_utc_and_epoch_ms` 於 `observability/` 並匯出於 `core.foundation.__all__`，同步更新 `test_core_architecture.py` 拓撲白名單與 `core/` 直接匯入。 | DR-02 | P0 |
| **FR-03** | `core.foundation` Mode A 清理 | 移除 `observability` 單行私有殼 `_is_symlink_stat` / `_is_symlink_path` 與多餘 `primitives` 轉匯出；依母計畫裁決移除 0 生產呼叫之 `FlightLogRouter.module_log_path` 收斂為純 3 軌路由並刪 `_LEGACY_TEST_SANDBOX_ENV_KEY`；抽離 `_rss_abi.py` 統一 Win32/Linux/Darwin 即時 RSS 探測；清理跨檔私有匯入與魔術常數。 | DR-03 | P1 |
| **FR-04** | `core.filesystem` P0 安全與 I/O 修復 | `SpcCapturedRegistryView.match_path` 改與 `SpaceRegistry.match_path` 共用純 `os.lstat`（`_probe_target_lstat_kind`）與 `pos_entry_prefixes` O(1) 快篩；`vfs_read_bytes_posix_fast_path` 驗明 `S_ISREG` 後補呼 `os.set_blocking(fd, True)` 與 `os.set_inheritable(fd, False)`。 | DR-04 | P0 |
| **FR-05** | `vfs/policy.py` 與 `space/control_plane.py` 正交拆分及 Mode A 收斂 | 拆出 `vfs/policy.py`（Scheme/控制面隔離矩陣）與 `space/control_plane.py`（統一控制面保留區 SSOT，消費 `HOST_CONTROL_FILENAMES`）；刪除 3 處 1 行轉發殼、`SpcCompiledRuleSet.items`/`_rules`；降格 `ModuleDatabase.open_readonly_connection` 與移除 `SpaceRegistry.build_stateless_readonly_*` 殼層並同步更新呼叫端；聚合 `bytes`/`stream` 原子寫入與 20ms Racy-Clean 清理骨架、修正 `move_root_lens` 型別、分解高巢狀函式、補齊 DDL Savepoint 游標 `.close()`。 | DR-05 | P0 |
| **FR-06** | 底層 6 支測試純化與負向覆蓋補強 | 將全樹複製整合測試移出 `test_core_architecture.py`；重整 `test_foundation.py` 碎片方法並補齊 `observability.streams` / `errors` / `env_policy` 單元測試；歸位 `test_space.py` (~1,150L) 與 `test_storage.py` (189L) 錯置之 `vfs`/`storage` 測試、下沉 `_provision_vfs_hub` 至 `_unit_helpers.py`、修正 `walker.os.scandir` Mock 靶點、拆解 923L 巨型方法，補齊 `ET-FS-01`..`ET-SPC-01`。 | DR-06 | P1 |
| **EC-01** | 非法脫敏規格／符號連結／非阻塞讀寫與游標釋放邊界 | 非法 `ConditionalValueRedactionRule` 拋 `ValueError`；`SpcCapturedRegistryView.match_path` 遇指向外部目錄之 Symlink 零穿透；`FileLock` 雙共享升級觸發 `ILLEGAL_LOCK_REENTRANCY`；`readonly_factory` 旁支動態空間損毀時降級最小唯讀閉包；`-W error::ResourceWarning` 零句柄洩漏。 | DR-01..06 | P0 |
| **NFR-01** | 100% 行為等價、零禁拆違規與嚴格驗證 | 嚴守 `database.py`/`lock.py`/`watcher.py`/`scanner.py`/`walker.py`/`compiler.py`/`codec.py`/`proc.py` 禁拆紅線；`dev check --all --strict`、`dev test core -j 2`、`core@build --force`、`ast sync`、`kdb docs check` 100% 綠燈；生產註解零審計或工單編號。 | DR-01..06 | P0 |

- **既有踩坑與限制備忘**：
  - 保留 `virtiofs` SQLite `?mode=rw` + `PRAGMA query_only = ON`、Windows 四斜線 UNC 與重解析點標籤精準過濾（僅攔 `SYMLINK` / `MOUNT_POINT`）。
  - `core.foundation.__all__` 與 `_LAZY_EXPORTS` 鍵必須 100% 排序對齊；`core.surface.sdk.__all__` 與 `advanced.__all__` 維持互斥。
  - `vfs._KERNEL_ONLY_SCHEMES`（含 `yscb.host`）與 `space._SPC_KERNEL_ONLY_SCHEMES`（不含 `yscb.host`）語意刻意不同，禁止合併；`HOST_CONTROL_FILENAMES` 為 4 檔，`space` 額外聯集 `.yscbignore`。
  - `primitives.is_env_token_truthy`（負向表決）與 `is_strict_truthy_env_token`（正向白名單）語意不同，嚴禁混用。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：維持 `core.foundation` 零上層依賴（`primitives` -> `{env_policy, json_strict, glob_matcher, _rss_abi}` -> `{errors, dag, codec, observability, profiler, proc}`）與 `core.filesystem` 嚴格單向（`fs -> vfs -> storage -> space`）。`surface.cli` 透過 `cli_redaction_flag_spec()` 注入完整 `CliRedactionFlagSpec`（含 `conditional_value_rules`），而 `foundation.profiler` 保留內建預設規則供未注入之 Daemon/Worker 路徑安全脫敏。
- **測試策略歸類**：重構與效能優化 + 既有缺陷修復 → 擴充並純化既有子系統測試檔：`yscb/source/core/tests/test_core_architecture.py`、`test_foundation.py`、`test_fs.py`、`test_vfs.py`、`test_storage.py`、`test_space.py`、`_unit_helpers.py`、`_ast_audit_helpers.py`、`_paths.py`、`test_surface_bootstrap.py`（配合移除 `SpaceRegistry.build_stateless_readonly_*` 更新呼叫點）。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/foundation/primitives.py` | Modify | 保留值物件、型別／路徑／重解析點守衛並定錨 `HOST_CONTROL_FILENAMES`；剝離三正交軸至新模組 |
| `yscb/source/core/core/foundation/env_policy.py` | New | 承接環境變數白名單、AI/CI 偵測、`CallerMode` 優先序與共用環境清洗器／嚴格真值判定 |
| `yscb/source/core/core/foundation/json_strict.py` | New | 承接嚴格 JSON 型別、解析、深度校驗與深拷貝原語 |
| `yscb/source/core/core/foundation/glob_matcher.py` | New | 承接線性時間 DP POSIX Glob 編譯器 |
| `yscb/source/core/core/foundation/_rss_abi.py` | New | 統一 Win32/Linux/Darwin 即時 RSS 記憶體探測 ABI（供 `profiler/rss.py` 與 `proc.py` 共用） |
| `yscb/source/core/core/foundation/observability/{__init__,rotator,cancel}.py` | Modify | 清理 `_is_symlink_*` 轉發殼與越界轉匯出，於 `cancel.py` 新增 `now_utc_and_epoch_ms` SSOT 並外提重試常數 |
| `yscb/source/core/core/foundation/profiler/{__init__,redaction,flight_log,rss,session}.py` | Modify | 引入 `ConditionalValueRedactionRule` 單掃描器與預設保底；移除 `module_log_path` 與顛倒別名；共用 `_rss_abi`；外提常數 |
| `yscb/source/core/core/foundation/{__init__,codec,proc}.py` | Modify | 更新 `_LAZY_EXPORTS` / `__all__` 映射新模組與 SSOT 符號；清理跨模組私有匯入與重複環境清洗／RSS 碼 |
| `yscb/source/core/core/surface/cli/parser.py` | Modify | `cli_redaction_flag_spec()` 顯式注入 `ConditionalValueRedactionRule` |
| `yscb/source/core/core/filesystem/fs/atomic.py` | Modify | 移除 `_is_stat_symlink_or_reparse` 殼層；聚合 `bytes`/`stream` 原子寫入外框；分解 `sync_tree_from_manifest` |
| `yscb/source/core/core/filesystem/vfs/{__init__,policy,mount,provider,readonly,scoped}.py` | New / Modify | 拆出 `vfs/policy.py`；補 POSIX `set_blocking`/`set_inheritable`；去重 `vfs_validate_scheme`、唯讀位元、寫入外框；修 `move_root_lens` 型別並分解高巢狀函式 |
| `yscb/source/core/core/filesystem/storage/database.py` | Modify | 降格 `open_readonly_connection` 為模組級 `stg_open_readonly_connection`；補 DDL savepoint 游標 `.close()` |
| `yscb/source/core/core/filesystem/space/{__init__,control_plane,rules,compiler,gitignore,persistence,readonly_factory,registry,scanner,walker}.py` | New / Modify | 拆出 `space/control_plane.py`；修復 `SpcCapturedRegistryView.match_path` 純 `lstat`；刪 `SpcCompiledRuleSet.items` 與 `SpaceRegistry.build_stateless_readonly_*`；統一 Racy-Clean 與空間清理交易；階段分解高巢狀函式 |
| `yscb/source/core/core/execution/runtime/services.py` 及直接匯入新分拆底座之 `core/` 模組 | Modify | 同步更新 `spc_build_stateless_readonly_*` 呼叫與分拆後 `env_policy`/`json_strict`/`glob_matcher` 匯入來源 |
| `yscb/source/core/tests/{_paths,_unit_helpers,_ast_audit_helpers,test_core_architecture,test_foundation,test_fs,test_vfs,test_storage,test_space,test_surface_bootstrap}.py` | Modify | 依 R01a/R02 完成測試歸位、碎片清理、Mock 靶點修正、`_ALLOWED_CORE_IMPORTS_BY_PREFIX` 更新與 `T-06` 負向補測 |

- **ADR-01**：`CliRedactionFlagSpec` 以不可變資料規則 `ConditionalValueRedactionRule` 描述條件值遮罩，同時於 `DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES` 保留 `config.set` / `config set` 預設保底，確保 `FlightLogRouter` 在無上層注入之 Daemon/Worker 環境絕不外洩密鑰。
- **ADR-02**：`core.foundation` 採物理拆分 + `__init__.py` PEP 562 單一公開門面，對 `core` 外部零破壞；內部直接匯入端同步更新為正準子模組，零保留轉發別名。

---

## 3. 介面與例外契約規格 (P03)

```python
# core.foundation.primitives (re-exported via core.foundation.__all__)
HOST_CONTROL_FILENAMES: Final[frozenset[str]]

# core.foundation.observability (re-exported via core.foundation.__all__)
def now_utc_and_epoch_ms() -> tuple[str, int]: ...

# core.foundation.env_policy (re-exported via core.foundation.__all__)
def is_strict_truthy_env_token(raw: Optional[str]) -> bool: ...
def sanitize_env_mapping_entries(
    env: Mapping[str, str], *, allowlist: frozenset[str],
) -> dict[str, str]: ...

# core.foundation.profiler.redaction (re-exported via core.foundation.__all__)
@dataclass(frozen=True, slots=True)
class ConditionalValueRedactionRule:
    command_sequences: tuple[tuple[str, ...], ...]
    positional_slots: tuple[str, ...]
    key_slot: str
    value_slot: str
    slot_flags: Mapping[str, str]
    force_redact_true_flags: frozenset[str] = frozenset()
    force_redact_false_flags: frozenset[str] = frozenset()

@dataclass(frozen=True, slots=True)
class CliRedactionFlagSpec:
    sensitive_flags: frozenset[str] = frozenset()
    non_value_flags: frozenset[str] = frozenset()
    two_token_value_flags: frozenset[str] = frozenset()
    known_eq_flags: frozenset[str] = frozenset()
    conditional_value_rules: tuple[ConditionalValueRedactionRule, ...] = ...

class FlightLogRouter:
    def __init__(
        self,
        logs_root: HostPath,
        *,
        config: Optional[FlightLogConfig] = None,
        env: Optional[Mapping[str, str]] = None,
        daemon_boot_id: str = "",
        redaction_spec: Optional[CliRedactionFlagSpec] = None,
    ) -> None: ...  # module_log_path removed (3-track router)

# core.filesystem.storage.database (internal module-level function, exported in core.filesystem.storage.__all__)
def stg_open_readonly_connection(physical_path: HostPath, uri_text: str) -> sqlite3.Connection: ...

# core.filesystem.space (exported via core.filesystem.space.__all__)
def build_stateless_readonly_matcher(...) -> Callable[[HostPath], bool]: ...
def build_stateless_readonly_owner_matcher(...) -> Callable[[HostPath, str], bool]: ...
```

- **錯誤與例外契約**：建構期型別／欄位違規拋 `ValueError`；符號連結或重解析點穿透拋 `YscbError(ErrorCode.ACCESS_DENIED)` 或 `SECURITY_GATED`；`FlightLogRouter.record_*` 維持磁碟異常 fail-open、輸入型別錯誤拋 `ValueError`；所有既有機制錯誤碼 100% 維持不變。
- **Bottom-Up 實作順序**：1. `core.foundation` 四軸拆分 + SSOT 常數 + `_rss_abi` + `observability` + `profiler` + `surface.cli` 注入 -> 2. 同步 `core/` 直接匯入並跑 `dev check` + `test_core_architecture`/`test_foundation` -> 3. `core.filesystem.{fs,vfs}` 修復與 `vfs/policy.py` 拆解 -> 4. `core.filesystem.{storage,space}` 修復、`space/control_plane.py` 與 `Mode A` 清理 -> 5. 6 支測試純化與 `T-06` 補強 -> 6. 雙層文件對齊與全套驗證熱部署。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：
  1. 若 `primitives.py` 拆檔後有遺漏之直接匯入或架構白名單未更新，將導致啟動失敗或架構測試報紅 -> 以 AST 腳本全倉掃描 `core/` 與 `tests/` 每處 `from core.foundation.primitives import`，並於改畢立即執行 `dev test core -k "test_core_architecture or test_foundation"` 驗證。
  2. `vfs/scoped.py` 與 `space/control_plane.py` 拆分時若誤改控制面保留集或覆蓋掛載優先序，將導致安全隔離回歸 -> 保留完整 `ScopedVfs`/`SpaceRegistry` 行為契約，逐條比對 `20%` 分歧規則（如 `.yscbignore` 與 `yscb.host`）。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/core/foundation.md` | Modify | 更新 `primitives` 四軸子模組表、`HOST_CONTROL_FILENAMES`/`now_utc_and_epoch_ms`、`ConditionalValueRedactionRule` 與純 3 軌飛行日誌描述 |
| **中觀 (`docs/`)** | `docs/core/filesystem.md` | Modify | 更新 `vfs/policy.py`、`space/control_plane.py`、純 `lstat` 匹配與 `stg_open_readonly_connection` / 模組級唯讀工廠契約 |
| **中觀 (`docs/`)** | `docs/core/README.md` | Modify / 免更 | 實讀確認若無受影響符號或結構變動則標免更，否則同步更新 |
| **微觀 (Docstrings)** | 本次異動之 `foundation/` 與 `filesystem/` 模組 | Modify | 更新新增／異動公開 API Docstring 與 Why-Driven 註解，零工單／審計編號 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：`core.foundation` 四軸拆分（`primitives`/`env_policy`/`json_strict`/`glob_matcher`）、SSOT 定錨（`HOST_CONTROL_FILENAMES`、`now_utc_and_epoch_ms`）、`_rss_abi`、`observability` 與 `profiler`（`ConditionalValueRedactionRule` + 3 軌路由）實作並同步全倉匯入
- [x] **TASK-02**：`core.filesystem.{fs,vfs}` 修復（POSIX `set_blocking`、`vfs/policy.py` 拆出、`bytes`/`stream` 同構聚合、型別修正與高巢狀分解）
- [x] **TASK-03**：`core.filesystem.{storage,space}` 修復（`SpcCapturedRegistryView.match_path` 純 `lstat`、`space/control_plane.py`、Mode A 死碼與無狀態殼清理、Racy-Clean 聚合、游標 `.close()` 與高巢狀分解）
- [x] **TASK-04**：6 支測試純化、跨檔方法歸位、Mock 靶點修正與 `T-06` 負向邊界測試補齊
- [x] **TASK-DOC**：同步更新新增／異動公開介面 Docstrings、Why-Driven 註解與中觀 `docs/core/`

> **BACKPROP 鐵律**：凡偏差等級為 `Major` 或 `Critical`，必須同步回寫本檔 §2/§3 並於下表「處置方式與同步狀態」明確標註 **`已回寫`**。

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | `now_utc_and_epoch_ms` 直接內聚於既有的 `observability/cancel.py`（未另建僅 10 行之 `time_utils.py`）並匯出於 `observability` 與 `core.foundation.__all__`。 | 已回寫 §2 |
| TASK-02 | Minor | `fs/atomic.py` 暫存檔名對齊自身檔頭規範與 `IGNORED_FS_PREFIXES` 改為同目錄 `.tmp_<pid>_<hex12>`，避免 64 碼 CAS `.blob` 檔名於 Windows 觸頂 260 字元路徑上限；`vfs/policy.py` 新增 `VfsRelocatedRoChild` 取代匿名 5-tuple 參數通過靜態架構檢查。 | 已同步實作與測試 |
| TASK-03 | Minor | 模組級唯讀工廠沿用 `build_stateless_readonly_matcher` / `build_stateless_readonly_owner_matcher` 命名匯出於 `core.filesystem.space.__all__`，維持最小簽章變更。 | 已回寫 §3 |
