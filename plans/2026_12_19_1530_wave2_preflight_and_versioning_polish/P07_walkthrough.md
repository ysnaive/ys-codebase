# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Wave 2 開工前置與零 CLI 膨脹外部版控收口  
> 建立日期：2026-12-19  
> 所屬主計畫：Core 2.0 Wave 1 -> Wave 2 銜接收口  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：以 **「+0 新指令 / +0 新群組 / +0 新旗標」** 之零 CLI 膨脹組合完成 Wave 2 開工前置（`M-01`、`M-02`）與外部下游版控／更新鏈 6 組高投報收口：
  1. **`M-01` `AccessPolicy` (`FR-01`)**：開放 Git 版控跨模組 `storage://` 可經 `vfs_access.extra_writable_schemes` 顯式授權（保留一般模組寫自身 `storage://@/`、`config.local`/`storage.local`/`cache` 嚴格不可授權），剔除 `authorized_readonly_schemes` 中之 `storage`/`config` 防分裂腦，並補鎖非 `core` 寫入 `config://core/` 與 `storage://core/` 防自提權。
  2. **`M-02` `dev 2.0` (`FR-02`)**：`dev/ast_rules.py` 針對 `FORBIDDEN_IMPLICIT_CWD` 完整追蹤 `os.path`/`posixpath`/`ntpath`/`from os import path` 與 `pathlib.{Path,PosixPath,WindowsPath}` 類／實例別名消除誤殺，`dev.md` 明文化 `dev/testing/` 宿主橋接層契約，`test_runner.py:229` 去靜默 `skipTest` 改顯式斷言。
  3. **啟動器版號方向比對與 DN-15 修復 (`FR-03`, `FR-04`)**：`core_v2/yscb.py` 宣告 `__version__ = "2.0.0.0"` 與預留常數 `BOOTSTRAP_PROTOCOL_VERSION = 2`；`UpdateChecker` 以靜態 AST 解析本地／遠端 `__version__` 進行方向比對（缺版號回退 LF-SHA256），並補回同 Major 鎖定與 `max(installed_core, candidate_core)` 相容過濾（`core@build` 免過濾）；`entrypoint.py` 對 `CRITICAL` 升格 `[CRITICAL UPDATE]` 並次行限量列摘要。
  4. **零膨脹預覽與 `releaser` 修正 (`FR-05`)**：`dev/releaser.py` 於滑動視窗裁剪後自 `index.json["versions"]` 剔除 `yanked: true` 並於 `releases[ver]` 補寫 UTC `released_at`；`yscb list --remote` 過濾 `yanked`/`.build` 降冪呈現最新 5 版並附帶升級候選／緊急度／跨主版提示。
  5. **團隊漂移偵測、快照整合與租約對齊 (`FR-06`)**：`ConfigStore.detect_installed_module_drift()` 供 `yscb status`（併入至多 3 筆 `snapshots` 與 `module_drift`）及 `entrypoint.py`（非 `--json`/`restore`/`init` 輸出單行漂移提示）共用；無版號變動之 `restore` 保留既有 `installed_at` 且 `restore --force` 必標 `core_mutated=True`；Daemon `quiesce` 租約調至 `300.0s` 對齊 Tier 1 venv 建置上限。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/filesystem/vfs/scoped.py` | Modify | `storage` 移出 `_MODULE_ISOLATED_SCHEMES` 並支援授權寫入；封鎖非 `core` 寫 `config://core/` 與 `storage://core/` |
| `core_v2/source/core/core/execution/runtime/services.py` | Modify | `_GRANTABLE_VFS_SCHEMES` 納入 `storage`；`authorized_readonly_schemes` 排除 `storage`/`config` |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | 同步 `authorized_readonly_schemes` 排除 `storage`/`config` |
| `core_v2/source/core/core/surface/sdk/client.py` | Modify | 同步 `authorized_readonly_schemes` 排除 `storage`/`config` |
| `core_v2/yscb.py` | Modify | 宣告 `__version__ = "2.0.0.0"` 與 `BOOTSTRAP_PROTOCOL_VERSION = 2` |
| `core_v2/source/core/core/metadata/config/matrix.py` | Modify | 新增 `ConfigStore.detect_installed_module_drift()` 唯讀漂移比對 |
| `core_v2/source/core/core/packaging/installer/update_checker.py` | Modify | 靜態 AST `__version__` 方向比對、公開靜態方法 `evaluate_module_candidate`（同 Major + `effective_core` 過濾） |
| `core_v2/source/core/core/packaging/installer/engine.py` | Modify | 無版號變動之 `restore()` 比對 `host_cfg.installed_modules` 保留原 `installed_at` |
| `core_v2/source/core/core/surface/bootstrap/system_module.py` | Modify | `list --remote` 降冪與升級／跨主版預覽、`status` 併入 `snapshots`/`module_drift`、`restore --force` `core_mutated=True`、`quiesce` `300s` |
| `core_v2/source/core/core/surface/cli/entrypoint.py` | Modify | `[CRITICAL UPDATE]` 限量摘要呈現與非 `--json`/`restore` 漂移單行提示 |
| `core_v2/source/dev/dev/ast_rules.py` | Modify | `FORBIDDEN_IMPLICIT_CWD` 完整追蹤 `os.path`/`posixpath`/`ntpath` 與 `pathlib` 類／實例別名 |
| `core_v2/source/dev/dev/releaser.py` | Modify | 視窗裁剪後自 `versions` 剔除 `yanked: true` 並於 `releases[ver]` 寫入 `released_at` |
| `core_v2/source/core/tests/{test_vfs_storage_space,test_metadata_packaging,_cli_e2e_suite}.py` | Modify | 補齊 `FR-01`、`FR-03`、`FR-04`、`FR-05`、`FR-06` 全正負向與端到端驗證（含 `FT-05` 3 項補測） |
| `core_v2/source/dev/tests/{test_checker,test_release,test_runner}.py` | Modify | 補齊 CWD 別名測試、`yanked` 淘汰與 `released_at` 測試、移除靜默 `skipTest` |
| `core_v2/sub_module_design/{filesystem/vfs,metadata/config,packaging/installer,surface/composition_and_bootstrap,dev/dev}.md` | Modify | 1:1 同步 5 份 Active Living Specs |
| `core_v2/handoff.md`、`CHANGELOG.md` | Modify | 刷新 Wave 2 開工就緒交接快照與全域變更日誌 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：100% 通過（`0 ResourceWarning`、`0 SyntaxWarning`）：
  - `verify_repo_meta.py`（`-B` & `-O -B`，排除工作區未追蹤 `ast/ast.md` 草案）：`[PASS]`（Launcher 純標準庫 + Py3.11 f-string + 19/19 活規格 1:1 對齊）。
  - `dev check dev`（`-B` & `-O -B`）：`[PASS]`（`files=27, contract=ok, fails=0, warns=0`）。
  - `dev test dev --all-scopes`（`-B` & `-O -B`）：**`55/55 PASSED`**（`57.67s` / `58.43s`）。
  - `dev test core --all-scopes --no-check`（`-B`）：**`121/121 PASSED`**（`101.96s`）；`dev test core --no-check`（`-O -B`）：**`65/65 PASSED`**（`18.35s`）；補齊 `FT-05` 後重跑 `test_caller_mode_and_security_matrix`（`1/1`）與 `architecture`（`8/8`）全綠。
  - Pre-UX 唯讀冷眼盲審（Round 2 複核）：**`REVIEW_STATUS: PASSED`**。
- **實機 UX / 人工驗證**：`UX-01` 經開發者明確標定為 **`[跳過/免測]`**（不修改未追蹤之 `ast/ast.md` 與 `verify_repo_meta.py`）。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md`、`core_v2/handoff.md` | 已交付 | 追加本次高階摘要並刷新 Wave 2 交接入口 |
| **中觀 (Meso)** | `core_v2/sub_module_design/{vfs,config,installer,composition_and_bootstrap,dev}.md` | 已交付 | 5 份 Active Living Specs 1:1 對齊公開方法與行為契約（1.x `docs/` 依隔離邊界免更） |
| **中觀 (Meso)** | `docs/<Category>/DESIGN_NOTES.md` | 免更 | 1.x `docs/` 零觸碰且 2.0 活規格已直接承載不變量，防 DN 膨脹 |
| **微觀 (Micro)** | 受影響源碼檔 Docstrings | 已交付 | 所有新增／調整方法均具契約與動機 Docstring，零工單編號噪音 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack；嚴守 `53+38` SDK 鎖定與零 CLI 膨脹。
- [x] **測試完整覆蓋**：所有新增與回歸測試 100% 通過，無跳過或放寬之斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
refactor(core_v2): wave 2 pre-flight access/ast fixes and zero-bloat versioning polish
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_19_1530_wave2_preflight_and_versioning_polish` 驗證 100% Passed。
