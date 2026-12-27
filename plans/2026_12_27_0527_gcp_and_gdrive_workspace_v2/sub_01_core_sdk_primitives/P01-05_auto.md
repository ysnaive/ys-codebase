# 連續推進綜合規格與實作紀錄：`sub_01_core_sdk_primitives` (Auto-Merged Plan)

> **建立日期**：2026-12-27  
> **上游討論**：[R01_gcp_support_v2_design.md](../R01_gcp_support_v2_design.md)、[R02_gdrive_workspace_v2_design.md](../R02_gdrive_workspace_v2_design.md)、[batch_blueprint.md](../batch_blueprint.md)  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 需求規格與邊界契約 (P01)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 對應決策 | 優先級 |
| :--- | :--- | :--- | :---: | :---: |
| **FR-01** | `ScopedVfs.write_stream` 原子串流寫入 | 新增 `atomic_write_stream`、`VfsProvider.write_stream_atomic` 與 `ScopedVfs.write_stream(uri, chunks, *, executable=None, owner_only=False) -> int`，透過同目錄 `.tmp_` 串流寫入並原子替換，支援 `PhysicalDirectoryProvider` 與 `MemoryVfsProvider`，自動走 `_prepare_mutation`、唯讀穿透檢查、`VfsEchoGuard` 與防 symlink 守門 | A-01 | P0 |
| **FR-02** | `TaskContext` 受控 TTY 互動 I/O | `TaskContext` 新增 `tty_write(text)`、`tty_read_line(prompt="")`、`tty_read_secret(prompt="")`；`_StepTaskContext` 僅於 `spec.interactive_tty=True` 時讀寫互動終端，否則 Fail-Closed 拋 `ErrorCode.TTY_REQUIRED` | A-02 | P0 |
| **FR-03** | `owner_only` POSIX `0o600` 原子建檔權限 | `ScopedVfs.write_bytes` 與 `write_stream` 支援 `owner_only: bool = False`（`config.local://` 既有強制 `0o600` 維持不變；顯式 `owner_only=True` 於 POSIX 同樣以 `0o600` 原子建檔） | A-04 | P1 |
| **FR-04** | 公開 `CORE_CONFIG_SET_REF` 與 `JsonObject` SDK 匯出 | `core.surface.sdk` 新增匯出 `CORE_CONFIG_SET_REF`、`ConfigSetInput`、`ConfigSetOutput`（60 符號）；`core.surface.sdk.advanced` 新增匯出 `JsonObject`（45 符號）；維持主／進階 SDK 嚴格互斥 | B-03 / A-03 | P1 |
| **EC-01** | 串流寫入中途中斷零殘留 | `chunks` 迭代器中途拋錯（如網路斷線或 `TaskCancelledException`）或含非 `bytes` 元素時，`.tmp_` 於 `finally` 自動清除且既有目標檔不被破壞 | A-01 | P0 |
| **EC-02** | 非互動任務呼叫 TTY 原語攔截 | `interactive_tty=False` 任務呼叫任一 `tty_*` 方法必拋 `YscbError(ErrorCode.TTY_REQUIRED)`，絕不觸碰標準串流 | A-02 | P0 |
| **NFR-01** | 六域單向 DAG 與零回歸 | 嚴守 `foundation -> filesystem -> metadata -> packaging -> execution -> surface` 單向依賴；`dev check core --strict` 與 `dev test core --all-scopes -j 2`（`-W error::ResourceWarning`）全綠 | dev-mod-core | P0 |

- **既有踩坑與限制備忘**：遵循 `dev-mod-core` — `core.surface.sdk.__all__` 與 `advanced.__all__` 嚴格互斥且與 `_LAZY_EXPORTS` 一致；同步更新 `test_surface_sdk.py` 符號計數斷言、`yscb/source/core/README.md` 與 `docs/core/{spec,reference}.md`。

---

## 2. 架構設計與異動檔案清單 (P02)

- **架構分層與資料流**：
  - `filesystem.fs.atomic.atomic_write_stream` → `filesystem.vfs.provider` (`VfsProvider` / `PhysicalDirectoryProvider` / `MemoryVfsProvider`) + `mount` (`_VfsUndefinedProvider` / `_VfsSubpathAliasProvider`) → `filesystem.vfs.scoped.ScopedVfs.write_stream` / `write_bytes(..., owner_only=...)`。
  - `execution.runtime.contracts.TaskContext.tty_*`（預設拋 `TTY_REQUIRED`）→ `execution.runtime.module_slot._StepTaskContext.tty_*`（依 `spec.interactive_tty` 放行並安全處理非 TTY 測試管線之 `tty_read_secret`）。
  - `surface.sdk.declarative` 定義 `ConfigSetInput`、`ConfigSetOutput`、`CORE_CONFIG_SET_REF`（由 `surface.bootstrap.system_contracts` 復用 `ConfigSetInput` 維持單向 DAG），並匯出至 `surface.sdk`；`JsonObject` 由 `foundation` 匯出至 `surface.sdk.advanced`。
- **測試策略歸類**：功能擴充 → 既有子系統測試檔擴充：`yscb/source/core/tests/test_vfs_storage_space.py`（`write_stream`、`owner_only`、中途中斷零殘留、記憶體/實體雙後端與 `VfsEchoGuard`）、`yscb/source/core/tests/test_surface_sdk.py`（SDK 匯出計數、`CORE_CONFIG_SET_REF` 往返與實呼、`tty_*` 正負向測試）。

| 檔案路徑 | 變更類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/filesystem/fs/atomic.py` | Modify | 新增 `atomic_write_stream` 與 `_write_stream_and_fsync_temp` |
| `yscb/source/core/core/filesystem/fs/__init__.py` | Modify | 匯出 `atomic_write_stream` |
| `yscb/source/core/core/filesystem/vfs/provider.py` | Modify | `VfsProvider` 與實體／記憶體後端補 `write_stream_atomic` 與 `owner_only` |
| `yscb/source/core/core/filesystem/vfs/mount.py` | Modify | `_VfsUndefinedProvider` 與 `_VfsSubpathAliasProvider` 補 `write_stream_atomic` |
| `yscb/source/core/core/filesystem/vfs/scoped.py` | Modify | `ScopedVfs` 新增 `write_stream` 並於 `write_bytes` / `write_stream` 補 `owner_only` |
| `yscb/source/core/core/execution/runtime/contracts.py` | Modify | `TaskContext` 新增 `tty_write` / `tty_read_line` / `tty_read_secret` |
| `yscb/source/core/core/execution/runtime/module_slot.py` | Modify | `_StepTaskContext` 實作受控 `tty_*` 與 `interactive_tty` 門禁 |
| `yscb/source/core/core/surface/sdk/declarative.py` | Modify | 定義 `ConfigSetInput`、`ConfigSetOutput`、`CORE_CONFIG_SET_REF` |
| `yscb/source/core/core/surface/bootstrap/system_contracts.py` | Modify | 復用 `core.surface.sdk.declarative.ConfigSetInput` |
| `yscb/source/core/core/surface/sdk/__init__.py` | Modify | 匯出 `CORE_CONFIG_SET_REF`、`ConfigSetInput`、`ConfigSetOutput`（60 符號） |
| `yscb/source/core/core/surface/sdk/advanced/__init__.py` | Modify | 匯出 `JsonObject`（45 符號） |
| `yscb/source/core/tests/test_vfs_storage_space.py` | Modify | 補 `write_stream`、`owner_only` 與中斷零殘留測試 |
| `yscb/source/core/tests/test_surface_sdk.py` | Modify | 更新 SDK 符號計數並補 `CORE_CONFIG_SET_REF` 與 `tty_*` 正負向測試 |
| `yscb/source/core/README.md` | Modify | 同步公開 SDK 符號清單與 `ScopedVfs`/`TaskContext` 新原語 |

- **ADR-01**：採用 `ScopedVfs.write_stream(uri, chunks)` 而非回傳可寫 `BinaryIO` 的 `open_write()`，徹底根除呼叫端遺漏 `close()` 造成之 `ResourceWarning` 與未提交半寫殘檔風險，同時讓 `GcpTransport.download_to_vfs` 保持 `< 256 KiB` 記憶體占用並統一支援實體與記憶體 VFS。

---

## 3. 介面與例外契約規格 (P03)

```python
# core.filesystem.vfs.scoped.ScopedVfs
def write_bytes(
    self, uri: SemanticUri | str, data: bytes, *, executable: Optional[bool] = None, owner_only: bool = False
) -> None: ...

def write_stream(
    self, uri: SemanticUri | str, chunks: Iterable[bytes], *, executable: Optional[bool] = None, owner_only: bool = False
) -> int: ...

# core.execution.runtime.contracts.TaskContext
def tty_write(self, text: str) -> None: ...
def tty_read_line(self, prompt: str = "") -> str: ...
def tty_read_secret(self, prompt: str = "") -> str: ...

# core.surface.sdk
@dataclass(frozen=True, slots=True)
class ConfigSetInput:
    module: Annotated[str, Arg(name="module", summary="Target module ID")]
    key: Annotated[str, Arg(name="key", summary="Dotted configuration key")]
    value: Annotated[str, Arg(name="value", summary="JSON value or string literal")]
    local: Annotated[bool, Option(summary="Write to machine-local config.local/ layer")] = False

@dataclass(frozen=True, slots=True)
class ConfigSetOutput:
    summary: str
    data: JsonObject
    code: int = 0

CORE_CONFIG_SET_REF: TaskRef[ConfigSetInput, ConfigSetOutput]
# core.surface.sdk.advanced -> 新增匯出 JsonObject
```

- **錯誤與例外契約**：`write_stream` 遇非 `bytes` 塊拋 `ValueError`、唯讀/權限違規拋 `YscbError(READONLY_VIOLATION / ACCESS_DENIED)`、迭代器異常原樣向上傳播並保證清除 `.tmp_`；`tty_*` 於非 `interactive_tty` 任務一律拋 `YscbError(ErrorCode.TTY_REQUIRED)`。
- **Bottom-Up 實作順序**：`fs/atomic.py` → `vfs/provider.py` + `mount.py` + `scoped.py` → `runtime/contracts.py` + `module_slot.py` → `sdk/declarative.py` + `bootstrap/system_contracts.py` + `sdk/__init__.py` + `sdk/advanced/__init__.py` → 單元／整合測試與 `README.md`。

---

## 4. 實作步驟與雙層文檔衝擊規劃 (P04)

- **架構靈魂拷問與防護解法**：若 `write_stream` 中途 `chunks` 拋出取消或網路例外，是否留下殘檔或污染既有目標？解法：完整複用 `atomic_write_bytes` 之同目錄 `.tmp_<pid>_<hex12>` + `finally: os.remove(tmp_path)` 與 `before_replace` 順序，失敗必零殘留且目標檔維持原狀。

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/core/spec.md`, `docs/core/reference.md`, `docs/core/filesystem.md`, `docs/core/execution.md` | Modify | 同步 `ScopedVfs.write_stream` / `owner_only`、`TaskContext.tty_*` 與 SDK 60/45 符號表 |
| **微觀 (Docstrings)** | 上述所有修改之 `core/` 源碼檔與 `yscb/source/core/README.md` | Modify | 補齊新公開方法與 DTO Docstring 與 Why-Driven 註解 |

- [x] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成

---

## 5. 實作任務清單與偏差紀錄 (P05)

- [x] **TASK-01**：實作 `atomic_write_stream`、`VfsProvider.write_stream_atomic`、`ScopedVfs.write_stream` 與 `owner_only` 支援
- [x] **TASK-02**：實作 `TaskContext` 與 `_StepTaskContext` 受控 `tty_write` / `tty_read_line` / `tty_read_secret`
- [x] **TASK-03**：定義與匯出 `CORE_CONFIG_SET_REF`、`ConfigSetInput`、`ConfigSetOutput`（`core.surface.sdk`）與 `JsonObject`（`core.surface.sdk.advanced`）
- [x] **TASK-04**：補齊 `test_vfs_storage_space.py` 與 `test_surface_sdk.py` 測試並通過 `dev check core --strict` 與 `dev test core --all-scopes -j 2`
- [x] **TASK-DOC**：同步更新公開介面 Docstrings 與 `yscb/source/core/README.md`（中觀 `docs/core/` 已同步並過 `kdb docs check`）

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | 將底層標準串流函式 `tty_write_stdout` / `tty_read_stdin_line` / `tty_read_stdin_secret` 集中置於 `core/foundation/observability.py` 並透過 `core.foundation.__all__` 匯出供 `module_slot.py` 呼叫，同時於 `yscb/config/dev/config.project.json` 登記 `observability.py` 之 `FORBIDDEN_DAEMON_KILLER` 豁免，確保 `module_slot.py` 維持零直接標準流存取 | 已落實且通過 `dev check core --strict` 與 `test_core_architecture` |
