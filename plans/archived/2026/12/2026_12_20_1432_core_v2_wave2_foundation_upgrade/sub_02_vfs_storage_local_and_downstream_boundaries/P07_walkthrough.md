# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Core 2.0 `storage.local://` 跨模組唯讀、同倉唯讀邊界對齊與下游契約補強 (`sub_02`)
> 建立日期：2026-12-20
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade
> 狀態：Completed
> 模型：Unknown

> 模板版本：v1.4

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：
  1. **`ScopedVfs` 方案 I 同倉唯讀與 `storage.local://` 跨模組唯讀**：將 `_MODULE_READ_ISOLATED_SCHEMES` 收斂為僅保護 `config.local`、移除 `allow_storage_local_root` 特例，實作直接入口＋涵蓋掛載兩層共址安全讀取黑名單（攔截機密 `config.local` / `yscb.config.local.json` / 暫存區與 4 純內核目錄 `yscb`/`yscb.venv`/`snapshot`/`module.mirror`，放行 `storage.local`/`cache`/`yscb.host` 非機密檔/`module` 及自訂別名），同步對齊 `_select_deepest_allowed_mounts` 與 `resolve_caller_uri`，所有寫入隔離 100% 不變。
  2. **`ReadonlyPolicy` POSIX `+x` 保留**：非 Windows 鎖定／解鎖改以位元遮罩 `& ~0o222` / `| 0o200` 冪等保留既定執行位元（`0o755<->0o555`、`0o644<->0o444`）。
  3. **`uri_schemes.config_binding` 支援 `SemanticUri` 與 2 段模組根對齊**：擴充 `extract_validated_uri_schemes` 偵測 `"://"` 走 `SemanticUri.parse` + `ctb_check_contributed_target_uri` + `bind_module`；放寬 `is_control_plane_reserved_path(..., allow_any_module_storage=True)` 支援 2 段有效模組儲存根。
  4. **`system_module.py` 同倉控制面與 `core.tasks.list` (`SDK_ONLY`)**：放寬同倉跨模組已脫敏 2x2 組態讀（跨倉與寫鎖不變）；對齊 `core.uri.{list,resolve,to_uri,check}`（動態深層覆蓋掛載判定 + `_is_host_secret_uri`）與 `core.space.*` 全部 4 處同倉可見度過濾；新增 `TasksListInput` 與 `core.tasks.list`（`TaskExposure.SDK_ONLY`，復用 `kernel.list_route_specs()`，零 CLI 暴露）。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/filesystem/vfs/scoped.py` | Modify | 收斂 `_MODULE_READ_ISOLATED_SCHEMES`、移除 `allow_storage_local_root`、實作兩層共址安全讀黑名單並對齊 `_select_deepest_allowed_mounts`/`resolve_caller_uri` |
| `core_v2/source/core/core/filesystem/vfs/readonly.py` | Modify | POSIX 鎖定/解鎖保留 `+x` 位元並更新 Docstring |
| `core_v2/source/core/core/metadata/contributes/surface_helpers.py` | Modify | `extract_validated_uri_schemes` `config_binding` 支援 `SemanticUri` 目標與安全校驗 |
| `core_v2/source/core/core/metadata/contributes/workspace_builtins.py` | Modify | `is_control_plane_reserved_path(..., allow_any_module_storage=True)` 放寬為 2 段有效模組根 |
| `core_v2/source/core/core/surface/bootstrap/system_module.py` | Modify | 同倉跨模組脫敏組態讀、`core.uri.*` 動態讀黑名單、`core.space.*` 4 處同倉可見度對齊、`TasksListInput` 與 `core.tasks.list` (`SDK_ONLY`) |
| `core_v2/source/core/core/surface/bootstrap/__init__.py` | Modify | 匯出 `TasksListInput` 至 `__all__` |
| `core_v2/sub_module_design/filesystem/vfs.md` | Modify | 1:1 同步 `ScopedVfs` 與 `ReadonlyPolicy` 契約 |
| `core_v2/sub_module_design/surface/composition_and_bootstrap.md` | Modify | 1:1 同步 `TasksListInput`、`CoreSystemModule.tasks_list` 與 `core.tasks.list` 契約 |
| `core_v2/source/core/tests/test_vfs_storage_space.py` | Modify | 更新既有讀隔離斷言改以 `config.local`/4 內核目錄守衛並新增方案 I 與 `+x` 測試 |
| `core_v2/source/core/tests/test_metadata_packaging.py` | Modify | 新增 `config_binding` `SemanticUri` 與 2 段模組根邊界測試 |
| `core_v2/source/core/tests/_cli_e2e_suite.py` | Modify | 對齊既有控制面斷言並新增同倉/跨倉組態、URI、Space 與 `core.tasks.list` E2E 測試 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：100% 通過（`-O -B -W error::ResourceWarning -W error::SyntaxWarning`，0 `ResourceWarning` / 0 `SyntaxWarning`）：
  - `dev test core --no-check`：`70/70 PASS`（含 `test_vfs_storage_space` 20/20、`test_metadata_packaging` 11/11、`test_core_architecture` 8/8）
  - `dev test core --no-check --e2e -k test_surface_cli`：`14/14 PASS`（含 `test_sdk_cross_module_tasks_index_compilation` 複驗 1/1 PASS）
  - `dev check dev`：`files=27, fails=0, warns=0`；`dev test dev --all-scopes`：`55/55 PASS`
  - `verify_repo_meta.py --launcher` PASS；18 份 Core 活規格 1:1 AST 校驗 `18_CORE_SPECS_OK`
  - Pre-Code Analyze Gate 與 Pre-UX 唯讀冷眼盲審：均 `REVIEW_STATUS: PASSED`
- **實機 UX / 人工驗證**：`UX-01` 標記為 `[跳過/免測]`（開發者明確指示免測並結案 commit；後續於 `sub_04` 彙總全套件跨平台驗證）。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 免更（留待傘計畫收尾） | 依傘計畫規劃於 `sub_04` 結案時一次彙總 Wave-2 升級條目 |
| **中觀 (Meso)** | `core_v2/sub_module_design/filesystem/vfs.md` | 已交付 | 1:1 同步 `ScopedVfs` 方案 I 讀黑名單與 `ReadonlyPolicy` POSIX `+x` 契約（通過 18 Core 活規格 AST 校驗） |
| **中觀 (Meso)** | `core_v2/sub_module_design/surface/composition_and_bootstrap.md` | 已交付 | 1:1 同步 `TasksListInput`、`CoreSystemModule.tasks_list` 與 `__all__`（通過 18 Core 活規格 AST 校驗） |
| **中觀 (Meso)** | `docs/**`（含 `DESIGN_NOTES.md`） | 免更（1.x 零觸碰邊界） | 本傘計畫嚴守 1.x 主線零觸碰邊界 |
| **微觀 (Micro)** | `scoped.py`, `readonly.py`, `surface_helpers.py`, `workspace_builtins.py`, `system_module.py` | 已交付 | 更新所有修改方法 Docstring，零票號字樣、零 `Any`/`print`/`assert` |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack。
- [x] **測試完整覆蓋**：所有單元測試與整合測試 100% 通過，無跳過或被破壞之斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(core-v2): align same-workspace read boundaries, config_binding SemanticUri, POSIX +x lock, and core.tasks.list
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_20_1432_core_v2_wave2_foundation_upgrade/sub_02_vfs_storage_local_and_downstream_boundaries` 驗證 100% Passed。
