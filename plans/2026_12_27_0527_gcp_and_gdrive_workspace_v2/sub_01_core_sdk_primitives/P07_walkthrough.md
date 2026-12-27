# 交付成果總結與雙層文檔驗收報告：`sub_01_core_sdk_primitives` (Walkthrough)

> **建立日期**：2026-12-27  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：於 `yscb/source/core/` 補齊 `gcp-support 2.0` 與 `gdrive-workspace 2.0` 所需之 4 項基礎 SDK 原語：`ScopedVfs.write_stream` 原子串流寫入、`owner_only` POSIX `0o600` 原子建檔權限、`TaskContext` 受控互動終端原語（`tty_write`/`tty_read_line`/`tty_read_secret`），以及 `core.surface.sdk`（`CORE_CONFIG_SET_REF`/`ConfigSetInput`/`ConfigSetOutput`，共 60 符號）與 `core.surface.sdk.advanced`（`JsonObject`，共 45 符號）公開匯出。
- **關鍵設計取捨**：採 `ScopedVfs.write_stream(uri, chunks)` 取代回傳裸句柄，根除 `ResourceWarning` 與半寫殘留；將底層標準串流收斂至 `core.foundation.observability` 並於 `module_slot._StepTaskContext` 嚴守 `interactive_tty=True` 門禁，確保下游業務模組 0 豁免通過 `dev check --strict`。
- **驗證成果摘要**：`dev check core --strict` 0 fails / 0 warns；全量 168 案例（含新增正負向串流、權限、TTY 與 `CORE_CONFIG_SET_REF` 測試）全綠且 0 `ResourceWarning`；`kdb docs check docs/core --strict` 11/11 全綠；已打包並熱部署 `core@build`。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/filesystem/fs/atomic.py` | Modify | 新增 `_write_stream_and_fsync_temp` 與 `atomic_write_stream` |
| `yscb/source/core/core/filesystem/fs/__init__.py` | Modify | 匯出 `atomic_write_stream` |
| `yscb/source/core/core/filesystem/vfs/provider.py` | Modify | `VfsProvider` / `PhysicalDirectoryProvider` / `MemoryVfsProvider` 補 `write_stream_atomic` 與 `owner_only` |
| `yscb/source/core/core/filesystem/vfs/mount.py` | Modify | `_VfsUndefinedProvider` / `_VfsSubpathAliasProvider` 補 `write_stream_atomic` |
| `yscb/source/core/core/filesystem/vfs/scoped.py` | Modify | `ScopedVfs` 新增 `write_stream` 與 `write_bytes(..., owner_only=False)` |
| `yscb/source/core/core/foundation/observability.py` | Modify | 新增受控終端底層輔助 `tty_write_stdout`/`tty_read_stdin_line`/`tty_read_stdin_secret` |
| `yscb/source/core/core/foundation/__init__.py` | Modify | 公開匯出上述 3 個基礎終端輔助函式 |
| `yscb/source/core/core/execution/runtime/contracts.py` | Modify | `TaskContext` 新增 `tty_write`/`tty_read_line`/`tty_read_secret` 介面與 Fail-Closed 預設 |
| `yscb/source/core/core/execution/runtime/module_slot.py` | Modify | `_StepTaskContext` 依 `interactive_tty` 旗標實作受控 TTY 門禁 |
| `yscb/source/core/core/surface/sdk/declarative.py` | Modify | 定義 `ConfigSetInput`/`ConfigSetOutput`/`CORE_CONFIG_SET_REF` |
| `yscb/source/core/core/surface/sdk/__init__.py` | Modify | 匯出 `CORE_CONFIG_SET_REF`/`ConfigSetInput`/`ConfigSetOutput`（60 符號） |
| `yscb/source/core/core/surface/sdk/advanced/__init__.py` | Modify | 匯出 `JsonObject`（45 符號） |
| `yscb/source/core/core/surface/bootstrap/{system_contracts,system_groups,__init__}.py` | Modify | 復用 `core.surface.sdk.declarative.ConfigSetInput` 維持單向 DAG |
| `yscb/config/dev/config.project.json` | Modify | 於 `core.FORBIDDEN_DAEMON_KILLER` 登記 `core/foundation/observability.py` |
| `yscb/source/core/tests/{test_vfs_storage_space,test_surface_sdk,_ast_audit_helpers}.py` | Modify | 補齊 `write_stream`/`owner_only`/`tty_*`/`CORE_CONFIG_SET_REF` 測試與 SDK 60/45 斷言 |
| `yscb/source/core/README.md`、`docs/core/{reference,surface,filesystem}.md` | Modify | 同步 60/45 SDK 符號表與新原語契約 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/core/{reference,surface,filesystem}.md` | 已更新 | SDK 60/45 門面速查表、`write_stream`/`owner_only` 與 `tty_*` 與實作一致，且通過 `kdb docs check docs/core --strict`（11/11） |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/core/DESIGN_NOTES.md` | 免更 | 無新增反直覺妥協 |
| **微觀 (Docstrings)** | 上述異動源碼檔與 `yscb/source/core/README.md` | 已更新 | 新增公開 API 具備完整型別與例外 Docstrings，零工單編號殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(core): add ScopedVfs.write_stream, controlled TaskContext TTY I/O, and CORE_CONFIG_SET_REF SDK exports
```
