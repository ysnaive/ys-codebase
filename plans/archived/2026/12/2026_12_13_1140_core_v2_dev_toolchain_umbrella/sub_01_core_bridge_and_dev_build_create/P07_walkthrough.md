# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Core 2.0 統一能力橋接與 Dev 2.0 骨架 / `dev create` / `dev build` (`sub_01_core_bridge_and_dev_build_create`)  
> 建立日期：2026-12-13  
> 所屬主計畫：2026_12_13_1140_core_v2_dev_toolchain_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：
  1. **消除 Core 硬編碼 `dev` 特例（方案 B + `CoreConfig` 可覆寫預設值）**：新增 `resolve_vfs_access_policy(config_view)` 讀取 `config://core` 之 `vfs_access.{extra_writable_schemes, readonly_tunnel_modules}`（顯式白名單守門 + 拒 `core` 覆寫 + 缺席預設含 `dev` 開箱即用），取代 `factory.py` 與 `services.py` 硬編碼，讓任何下游自訂工具模組皆可在專案授權下獲得同等能力。
  2. **Core 公開 `SDK_ONLY` 契約編譯任務與 `_schema.json` Bug 修復（閉環 `TODO-35`）**：修復 `factory.py` fallback probe 誤寫 `.points_schema` 之 Bug（改用 `ContributesSchemaBundle.to_json()`）；新增 `SystemKernelPort` / `WorkspaceKernel.compile_module_source_contracts(...)` 與 `CoreSystemModule` `core.compile_contracts`，支援 `core` 內建直編與 Tier 0/1 兩段式隔離子行程編譯（免 `.venv` 副作用，絕不隱式 `pip install`），並替 `ProtectedModuleLoader` 增加選配 `modules_root` 參數。
  3. **首個 100% 純 SDK 下游模組 `core_v2/source/dev/`（`2.0.0.0`, Tier 0）**：落地 `dev create` 與 `dev build`（零內部 `core.*` 匯入、零裸 `open()`、零源碼樹污染、跨平台確定性 `ZipInfo.create_system = 3` 與固定時間戳、失敗不破壞既有 `.build/<mod>/`），並完成 `dev build dev` $\to$ `core.install dev@build` 實機安裝自舉驗證。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/execution/runtime/services.py` | Modify | 新增 `resolve_vfs_access_policy(config_view)`（顯式白名單守門 + 拒 `core` 覆寫）取代硬編碼 `dev_mid` |
| `core_v2/source/core/core/execution/runtime/module_slot.py` | Modify | `ProtectedModuleLoader.__init__` 新增向後相容選配參數 `modules_root: Optional[HostPath] = None` |
| `core_v2/source/core/core/execution/runtime/__init__.py` | Modify | 公開匯出 `resolve_vfs_access_policy` |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | 改用 `resolve_vfs_access_policy`；修復 L252/L2104 `_schema.json` 改用 `.to_json()`；實作 `compile_module_source_contracts`（含 Tier 1 已安裝 `.venv` 安全回退）與 `_LazyCliKernelSession` 委派 |
| `core_v2/source/core/core/surface/bootstrap/system_module.py` | Modify | 擴充 `SystemKernelPort`；新增 `CompileContractsInput`、`CompileContractsOutput` 與 `SDK_ONLY` 任務 `core.compile_contracts` |
| `core_v2/source/core/core/surface/bootstrap/__init__.py` | Modify | 匯出 `CompileContractsInput`、`CompileContractsOutput` |
| `core_v2/source/core/configurable/config.project.json.tmpl` | Modify | 補充預設 `vfs_access` 組態範本 |
| `core_v2/source/dev/{manifest.json,.yscbignore,configurable/config.project.json.tmpl,module_entry.py,dev/{__init__,models,scaffold,builder}.py}` | New | 新建 `dev 2.0` 純 SDK 模組骨架、`dev create` 與確定性 `dev build` 引擎 |
| `core_v2/sub_module_design/{execution/runtime,surface/composition_and_bootstrap,dev/dev}.md` | Modify | 1:1 同步活規格與 `dev.md` Stage 1 進度 |
| `core_v2/tests/{test_dev_build_create,test_gate0}.py` | New / Modify | 新增 Stage 1 專屬輕量測試套件並納入 `gate0` AST 自檢 |
| `CHANGELOG.md` | Modify | 追加本子計畫高階變更摘要 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：100% 通過（`-B` 與 `-O -B` 雙模式，`0 ResourceWarning`、`0 SyntaxWarning`）：
  - `test_dev_build_create.py`（`-B` / `-O -B`）：全數通過（涵蓋 `vfs_access` 預設／覆寫／白名單／`core` 阻擋、`_schema.json` 往返、Tier 1 兩段式、`dev create`、`dev build core/dev/<mod>/--all/--no-clean`、確定性 SHA-256 與 `core.install dev@build` 實機安裝自舉）。
  - `gate0`（`-B` 49.33s / `-O -B` 47.86s）：18 份 Active Living Specs 1:1 對齊、六域單向 DAG、12 份測試檔 AST 自檢 100% 通過。
  - Pre-Code 與 Pre-UX 兩階段獨立盲眼靜態審查皆達 `REVIEW_STATUS: PASSED`。
- **實機 UX / 人工驗證**：`UX-01` 標記為 `[跳過/免測]`（開發者顯式指示免測結案並 commit）。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 已更新 | 追加 `sub_01` 統一能力橋接與 `dev 2.0` Stage 1 摘要 |
| **中觀 (Meso)** | `core_v2/sub_module_design/{execution/runtime,surface/composition_and_bootstrap,dev/dev}.md`（`docs/` 屬 1.x 主線免更） | 已同步 | 1:1 對齊 `resolve_vfs_access_policy`、`ProtectedModuleLoader`、`SystemKernelPort`、`core.compile_contracts` 與 `dev.md` |
| **中觀 (Meso)** | `docs/<Category>/DESIGN_NOTES.md` | 免更 | 1.x 主線零異動，無新增非直覺工程妥協 |
| **微觀 (Micro)** | 源碼 Public API / 函式註解 | 已對齊 | 全新增與修改函式皆具精簡契約 Docstring，零工單註解 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack。
- [x] **測試完整覆蓋**：所有專屬單元／整合／自舉測試與 `gate0` 雙模 100% 通過，無跳過或被破壞之斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(core-v2): unify vfs_access capability policy, add core.compile_contracts, and implement dev 2.0 create/build
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_13_1140_core_v2_dev_toolchain_umbrella/sub_01_core_bridge_and_dev_build_create` 驗證 100% Passed。
