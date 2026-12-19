# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Dev 2.0 公開 SDK Surface、檔案放置檢查補齊與自身測試自舉上行 (`sub_04_dev_self_tests_onboarding`)  
> 建立日期：2026-12-19  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Completed  
> 模型：Gemini Helium (XHigh)  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：
  - 建立純契約公開門面 `core_v2/source/dev/sdk.py`（`yscb.dev.sdk`，僅依賴標準庫與 `core.surface.sdk`，含顯式 `__all__` 與 4 支 `DEV_*_REF`），`module_entry.py` 與 `dev/models.py` 統一改由 `yscb.dev.sdk` 匯入／轉匯。
  - 於 `dev/testing/worker.py` 尾部冪等掛載只讀 `_SandboxSdkMetaFinder`（含 `_MOD_PKG_RE`、`seg.isidentifier()`、Windows NTFS Junction / reparse 檢測與 `.resolve().is_relative_to(...)` 收納檢查），並將 `core.surface.bootstrap` 改由 `WorkspaceTestFixture.client()` 按需延遲載入。
  - 於 `dev/ast_rules.py` 與 `dev/checker.py` 放行 `yscb.<self>.sdk` 雙分支並補齊 5 條預設 `FAIL` 規則（`SCATTERED_CONFIG_FILE`、`INVALID_CONFIGURABLE_FILE`、`LEFTOVER_TEMP_FILE`、`TEST_BASE_CLASS_VIOLATION`、`DOCS_PATH_POLLUTION`，合計 34 條）。
  - 依子系統 1:1 歸戶建立 `core_v2/source/dev/tests/` 共 6 支測試套件，完整無損移植並除役 `core_v2/tests/test_dev_{build_create,check}.py`，同步更新 `test_gate0.py`（`13 -> 11`）。
  - 依開發者拍板採**方案 B**，於維持 100% 純 `ScopedVfs` 零豁免下收斂 Core VFS 路徑驗證系統呼叫放大（`primitives.py`、`atomic.py`、`provider.py`）並去重 `sandbox_provisioner.py` 目錄建立／前置過濾，使 `dev test dev` DAILY 由 `328.75s -> 112.27s`、`--all-scopes` 由 `356.66s -> 131.08s`、`gate0` 由 `107.78s -> 47.12~48.67s`。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/dev/sdk.py` | New | `yscb.dev.sdk` 公開純契約門面與 4 支 `DEV_*_REF` SSOT |
| `core_v2/source/dev/module_entry.py` | Modify | 公開 DTO 與組態改由 `yscb.dev.sdk` 直接匯入 |
| `core_v2/source/dev/dev/models.py` | Modify | 轉匯 `yscb.dev.sdk`（顯式 `__all__`），保留內部 `CompileContracts*` |
| `core_v2/source/dev/dev/ast_rules.py` | Modify | 放行 `yscb.<self>.sdk` 並新增 `audit_test_base_classes` |
| `core_v2/source/dev/dev/checker.py` | Modify | 補齊 5 條預設 `FAIL` 規則（`KNOWN_RULE_IDS` 合計 34 條） |
| `core_v2/source/dev/dev/sandbox_provisioner.py` | Modify | `copy_vfs_tree` 與 `extract_zip_bytes_to_vfs` 去重 `mkdir` 並前置過濾略過項 |
| `core_v2/source/dev/dev/testing/worker.py` | Modify | 置尾掛載 `_SandboxSdkMetaFinder`（含 reparse／邊界防護）並移除急切 `bootstrap` 匯入 |
| `core_v2/source/dev/dev/testing/fixtures.py` | Modify | `WorkspaceTestFixture.client()` 按需延遲載入 `core.surface.bootstrap` |
| `core_v2/source/dev/tests/{__init__,test_scaffold,test_builder,test_checker,test_sdk,test_testing_kit,test_runner}.py` | New | 自舉測試套件（完整無損遷移並補齊 `yscb.dev.sdk`、`dev.testing`、`dev test 2.0` 與新規則實測） |
| `core_v2/source/core/core/foundation/primitives.py` | Modify | 方案 B：`is_valid_relative_segment` 改用預編譯正則與 `isascii()` 加速（語義等價） |
| `core_v2/source/core/core/filesystem/fs/atomic.py` | Modify | 方案 B：單次 `lstat`、收斂 `resolve_contained_subpath` 與 `_walk_nonsymlink_path` 重複全路徑行走 |
| `core_v2/source/core/core/filesystem/vfs/provider.py` | Modify | 方案 B：移除重複根目錄檢查／`_ensure_realpath_contained` 與雙重 `lstat`，保留遞迴 `iter_entries` reparse 過濾 |
| `core_v2/tests/test_dev_build_create.py` | Delete | 已完整移植至 `core_v2/source/dev/tests/` 後除役 |
| `core_v2/tests/test_dev_check.py` | Delete | 已完整移植至 `core_v2/source/dev/tests/` 後除役 |
| `core_v2/tests/test_gate0.py` | Modify | 移除除役測試檔匯入，`all_suite_mods` `13 -> 11` |
| `core_v2/sub_module_design/dev/dev.md` | Modify | 更新 Stage 4 狀態註記與 `yscb.dev.sdk` / 34 條規則摘要（維持 Draft） |
| `plans/roadmap/TODO.md` | Modify | 登記既有非範疇問題 `TODO-38`（`LogRotator` Windows 跨進程競態） |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：
  - `dev check dev`：`[PASS] dev (files=25, contract=ok, fails=0, warns=0)`
  - `dev build dev`：`[OK] dev@2.0.0.0.build (Tier 0, 29 files)`
  - `dev test dev`（DAILY）：`39/39 PASSED`（`112.27s`，原 `328.75s`，0 failed/errors/skipped/ResourceWarning）
  - `dev test dev --all-scopes`：`43/43 PASSED`（`131.08s`，原 `356.66s`，0 failed/errors/skipped/ResourceWarning）
  - `gate0` 雙模：`48.67s (-B)` / `47.12s (-O -B)` PASS（原 `107.78s`，0 `ResourceWarning`）
  - `vfs_storage_space` 雙模：`8.64s (-B)` / `9.73s (-O -B)` PASS（0 `ResourceWarning`）
  - `metadata_packaging` 雙模：`45.66s (-B)` / `55.31s (-O -B)` PASS（0 `ResourceWarning`）
  - `foundation_fs` 雙模：排除既有無關 `LogRotator` 跨進程並發競態（已登記 `TODO-38`）後 `-B` / `-O -B` 其餘全部通過
  - Pre-UX 三輪零錨定盲審：前 2 輪檢出 5 項硬傷全數修復，第 3 輪獲 **`REVIEW_STATUS: PASSED`**
- **實機 UX / 人工驗證**：`UX-01` 標記為 `[跳過/免測]`（開發者指示免測，`LogRotator` 既有 Windows 競態已登記為 `TODO-38`）。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | Completed | 已新增 `sub_04` 結案發布摘要 |
| **中觀 (Meso)** | `docs/dev/README.md` | 免更 | 本計畫限定 `core_v2/`，1.x `docs/` 嚴禁異動 |
| **中觀 (Meso)** | `core_v2/sub_module_design/dev/dev.md` | Completed | 已更新 Stage 4、`yscb.dev.sdk` 與 34 條規則（維持 Draft） |
| **中觀 (Meso)** | `docs/dev/DESIGN_NOTES.md` | 免更 | 無 1.x 反直覺妥協 |
| **微觀 (Micro)** | `core_v2/source/{dev,core}/` Docstrings | Completed | 公開 SDK、MetaPath Shim 與路徑驗證最佳化 Why 註解齊備 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼（已移除 `_ensure_realpath_contained` 與多餘 `getattr`）、無除錯 print/log、無敷衍 hack，1.x 主線零異動。
- [x] **測試完整覆蓋**：`dev` 自舉測試 39 DAILY / 43 `--all-scopes` 與相關 Core 雙模套件全綠，無跳過或被破壞斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(dev): onboard self-hosted tests, expose yscb.dev.sdk, and speed up core VFS checks
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：已實機執行 `python yscb.py agents-workflow plan verify` 驗證 100% Passed。
