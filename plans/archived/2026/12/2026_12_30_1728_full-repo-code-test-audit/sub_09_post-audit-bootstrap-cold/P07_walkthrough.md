# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2026-12-31  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：
  1. **`REV-01`（`sub_08` Delta Post-Audit 修補）**：修正 `core/execution/runtime/step_host.py::run_parallel_with_inherited_tls` `--profile` 重複計帳缺陷（`scope_relative(profile_group)` 外包 `ThreadPoolExecutor` 與 `merge_subtree`），並於 `core.space.status_batch` 補齊 `ctx.cancel_token.raise_if_cancelled()`。
  2. **`REV-02`（母倉 Day-0 冷自舉根治）**：重構 `scripts/bootstrap_cabin.py` 為兩階段冷自舉（Phase 1 隔離 `core`+`dev` 建置並編譯完整契約包，杜絕 `yscb.py` `auto_restore_on_drift` 中途劫持；Phase 2 依拓撲序對原 `yscb.config.json` 其餘源碼模組執行 `dev build [--release]` 並由 `yscb --cold restore` 完整物化），並於 `core/packaging/installer/provider.py` 維持嚴格 SHA-256 Fail-Closed 同時強化缺失預編譯 `.zip` 之可執行診斷提示。
  3. **`REV-03`（模組生命週期 CLI 全面 `COLD_ONLY` 化）**：將 `dev` 全部 14 支生命週期 CLI 任務與 `core.fs.clean` 升級為 `DispatchMode.COLD_ONLY`（保留 `dev.health_check` 為 `HYBRID` 供 `doctor` 呼叫），與既已為 `COLD_ONLY` 之 `core.{install,update,restore,remove,purge,rollback,reload}`、`core.env.{repair,gc}`、`ast.clean`、`kdb.clean` 完全對齊。
- **驗證成果**：`dev check --all --strict` 10/10 PASS、`core` 144/144 PASS、`dev` 89/89 PASS、隔離全新 Clone Day-0 三場景（`main`／`HEAD`／CI）全綠（`rc=0`，零 stderr，零缺 `tasks.index.json`）、`kdb docs check --strict` 48/48 PASS、`doctor --cold --profile` `[OK]`（父層零重複計帳）。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/execution/runtime/step_host.py` | Modify | `run_parallel_with_inherited_tls` 以 `scope_relative(profile_group)` 外包 `ThreadPoolExecutor` 與 `merge_subtree` |
| `yscb/source/core/core/surface/bootstrap/system_module.py` | Modify | `get_space_status_batch` 迴圈補齊 `ctx.cancel_token.raise_if_cancelled()` |
| `yscb/source/core/core/surface/bootstrap/system_groups.py` | Modify | `core.fs.clean` 切換為 `DispatchMode.COLD_ONLY` |
| `yscb/source/core/core/packaging/installer/provider.py` | Modify | 保留嚴格 SHA-256 Fail-Closed，強化缺失預編譯 `.zip` 時源碼打包失敗之可執行診斷與修復建議 |
| `yscb/source/dev/module_entry.py` | Modify | 將全部 14 支 `dev` 生命週期 CLI 任務切換為 `DispatchMode.COLD_ONLY`（保留 `dev.health_check` 為 `HYBRID`） |
| `scripts/bootstrap_cabin.py` | Modify | 改採兩階段 Day-0 冷自舉（防 `auto_restore_on_drift` 劫持＋全倉源碼契約建置與 `restore` 物化） |
| `yscb/source/core/tests/test_surface_bootstrap.py` | Modify | 補上外層 `OuterDoctor` `scope_relative` 扣帳斷言 |
| `yscb/source/core/tests/test_packaging_installer.py` | Modify | 補上 `shafail` 缺預編譯 `.zip` 之 `PACKAGE_INTEGRITY_ERROR` 與修復指引斷言 |
| `yscb/source/dev/tests/test_sdk.py` | Modify | 補上 14 支 `COLD_ONLY` 與 `dev.health_check` `HYBRID` 契約斷言 |
| `docs/dev/reference.md` | Modify | 同步 14 支 `dev` CLI 任務皆為 `DispatchMode.COLD_ONLY` |
| `docs/core/reference.md` | Modify | 同步 `core.fs.clean` 為 `COLD_ONLY` |
| `docs/core/packaging.md` | Modify | 同步缺失預編譯 `.zip` 時嚴格 SHA-256 守門與修復指引 |
| `docs/_project/GUIDE.md` | Modify | 同步 `scripts/bootstrap_cabin.py` 兩階段 Day-0 冷自舉說明 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/`)** | `docs/dev/reference.md`、`docs/core/reference.md`、`docs/core/packaging.md`、`docs/_project/GUIDE.md` | 已更新 | `kdb docs check --strict` 48/48 PASS（0 errors / 0 warns） |
| **微觀 (Docstrings)** | 上列 `core`/`dev`/`bootstrap_cabin.py` 異動處 | 已更新 | 零工單編號殘留，註解簡潔對齊實作 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解零工單編號殘留。
- [x] **驗證與雙層文檔對齊**：`core`/`dev` 全量測試與 3 場景隔離 Day-0 自舉全綠，`docs/` 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
fix(core,dev,bootstrap): fix parallel profiler scope, harden Day-0 cabin bootstrap, and enforce COLD_ONLY lifecycle CLI
```
