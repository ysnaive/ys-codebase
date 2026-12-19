# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Dev 2.0 宣告式變更集、唯讀版控與發布管線、Core R1-b / `yscb://` 邊界修正與 `dev.md` 升格 Active Living Spec (`sub_06_dev_release_and_active_spec`)  
> 建立日期：2026-12-19  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Completed  
> 模型：Gemini Neon (High)  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **Core 2.0 最小邊界對齊（FR-01）**：移除 Core 內建 `module.release://`（15 → 14 協議，同步更新 `core/configurable/config.project.json.tmpl` 與 `vfs.md`）；放行並物化非保留 `yscb://<subdir>`（維持攔截裸 `yscb://`、專案 `@/`、模組綁定 `@/` 碰撞保留段、嵌套 `.git`、扁平工作區／跨工作區禁區與所有控制面樹）；於 `ContributesAggregator`、`SpaceRegistry`、`factory.py`、`services.py` 與 `client.py` 全鏈路落地 **R1-b** `authorized_readonly_schemes`（源自 `AccessPolicy.extra_writable_schemes`）。
- **Dev 2.0 變更集、唯讀穿隧與純淨發布管線（FR-02 ~ FR-04）**：新增 `core_v2/source/dev/contributes/core.json` 貢獻 `module.release:// -> yscb://release` 與 `dev/readonly`（鎖定 `module.release://**` 與 `module.source://*/manifest.json`）；新建 `dev/releaser.py` 實作 `dev change {add,list,clear}`、`dev manifest {show,set,dep,pip}`（共用 `checker.py` 12 鍵閉集、Core v2 `optional` 物件與 PEP 503/440 正規化、禁改 `version`）、`dev release-check`、`dev release`（DAG 拓撲序、單次折疊、排除 `tests/` 與 `.changes/`、≤ 20 MiB、選配 2D `release.retention`、`--sync-launcher`、耐用提交與失敗原子回滾、發射 `DEV_MODULE_RELEASED_EVENT`）與 `dev index-patch`，並於 `yscb.dev.sdk` 公開 10 支新 `TaskRef` 與 `DEV_MODULE_RELEASED_EVENT`；永久退役手動 `dev bump-*` 與 `dev release-git`。
- **`dev.md` 升格 Active Living Spec 與實機自舉閉環（FR-05）**：將 `core_v2/sub_module_design/dev/dev.md` 正式升格為 Active Living Spec 並納入 `verify_repo_meta.py`；新增 `test_release.py`（9 支測試，含空白目錄真實 `core_v2/yscb.py` Dogfooding 與 `.cache/logs/{daily,perf}/*.jsonl` 驗證）及 `test_vfs_storage_space.py` Core R1-b / `yscb://` 測試，同步完成 9 步本地實機試用全鏈路驗收。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/filesystem/vfs/{mount,scoped}.py` | Modify | 移除內建 `module.release://`（15→14 協議）與 `_YSCB_ROOT_RESERVED_FIRST_SEGS` `"release"` |
| `core_v2/source/core/core/execution/runtime/services.py` | Modify | 自預設白名單移除 `module.release`；物化非保留 `yscb://<subdir>`；貫通 R1-b `authorized_readonly_schemes` |
| `core_v2/source/core/core/metadata/contributes/{aggregator,surface_helpers,workspace_builtins}.py` | Modify | 移除內建 `module.release` 保留字；細化非保留 `yscb://<subdir>`（維持扁平/跨工作區與 `.git`/`@/` 隔離）；落地 R1-b |
| `core_v2/source/core/core/filesystem/space/{rules,registry}.py` & `surface/bootstrap/factory.py` & `surface/sdk/client.py` | Modify | 移除 `"release"` 保護硬編碼；全鏈路貫通 `authorized_readonly_schemes` 與非保留 `yscb://<subdir>` 物化 |
| `core_v2/source/core/configurable/config.project.json.tmpl` | Modify | 移除 `vfs_access.extra_writable_schemes.dev` 內殘留 `"module.release"` |
| `core_v2/source/dev/contributes/core.json` | New | 宣告 `uri_schemes["module.release"] -> yscb://release` 與 `spaces["readonly"]` |
| `core_v2/source/dev/dev/releaser.py` | New | 實作變更集、唯讀 `manifest.json` 穿隧、DAG 發布、原子回滾、2D `retention`、`index-patch` 與事件發射 |
| `core_v2/source/dev/{sdk.py,module_entry.py,configurable/config.project.json.tmpl,dev/{models,builder,checker,scaffold}.py}` | Modify | 擴充純契約 `yscb.dev.sdk`、掛載 `ChangeGroup`/`ManifestGroup`/`ReleaseGroup`、支援 `for_release` 排除 `tests/` 與 `.changes/` 並共用規範校驗 |
| `core_v2/source/dev/tests/{test_release,test_scaffold,test_sdk}.py` & `core_v2/source/core/tests/test_vfs_storage_space.py` | New / Modify | 新增發布／唯讀鎖／回滾／事件／2D 視窗／實機 `yscb.py` Dogfooding E2E 與 Core R1-b / `yscb://` 測試 |
| `core_v2/sub_module_design/{dev/dev,filesystem/vfs,filesystem/space,metadata/contributes}.md` & `core_v2/verify_repo_meta.py` | Modify | `dev.md` 升格 Active Living Spec、1:1 同步 Core 14 協議與 R1-b 活規格並更新 meta 稽核 |
| `CHANGELOG.md` & `plans/2026_12_13_1140_core_v2_dev_toolchain_umbrella/{umbrella_overview.md,sub_06_dev_release_and_active_spec/*}` | New / Modify | 登記 `sub_06` 結案、更新主計畫里程碑 5 並完成母傘狀計畫收官 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：
  - `dev check dev`：**`PASS`**（`files=27, contract=ok, fails=0, warns=0`）
  - `dev test dev --all-scopes`：**`53/53 PASSED`**（Round 1–3 盲審修復後重跑 `test_release.py` **`9/9 PASSED`**，含實機 `core_v2/yscb.py` Dogfooding 與 `.cache/logs/{daily,perf}/*.jsonl` 驗證）
  - `dev test core --no-check`：**`63/63 PASSED`**（含新增 `test_r1b_authorized_readonly_and_contributed_yscb_subpath`）；`test_metadata_packaging` 全量 **`16/16 PASSED`**；`test_surface_cli_e2e_bootstrap` **`PASS`**（扁平工作區 E2E）
  - `python -B -W error::ResourceWarning core_v2/verify_repo_meta.py`：**`PASS`**；22 支異動 `.py` AST 掃描 0 unused imports；4 輪零錨定盲審獲 **`REVIEW_STATUS: PASSED`**（0 Blockers）
- **實機 UX / 人工驗證**：**`[測試通過]`** — 完成 9 步空白目錄本地實機試用（產出發布倉 → `yscb init` → `install dev` → `dev create` + `file-lock status` OS 唯讀鎖 → `dev manifest` + `--profile dev check` → `dev build` + `dev test` → `dev change` + `dev release` → `dev index-patch` + `install hello_demo` + `--json` → `daemon` 熱/冷對比 `0.26 ms vs 593 ms` 與 `.cache/logs/{daemon,daily,perf}` 實檔檢閱）；延伸 UX 與路徑去 `.` 前綴打磨另立新計畫接續。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 已更新 | 登記 `sub_06` 與母傘狀計畫結案摘要 |
| **中觀 (Meso)** | `docs/<Category>/README.md` | 免更 | 1.x 主線文檔禁止異動（2.0 文檔載體為 `core_v2/sub_module_design/`） |
| **中觀 (Meso)** | `core_v2/sub_module_design/{dev/dev,filesystem/vfs,filesystem/space,metadata/contributes}.md` | 已更新 | `dev.md` 正式升格 Active Living Spec；Core 三份活規格 1:1 通過 `verify_repo_meta.py` 稽核 |
| **中觀 (Meso)** | `docs/<Category>/DESIGN_NOTES.md` | 免更 | 1.x 主線文檔禁止異動；本階段核心決策已收斂於 `dev.md` 與 `P00`/`P01-05` |
| **微觀 (Micro)** | Core 與 Dev 異動公開 API / 函式註解 | 已更新 | `releaser.py`、`sdk.py`、`builder.py`、`aggregator.py`、`registry.py`、`rules.py` Docstring 全數對齊 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack；1.x 主線與 `core.surface.sdk` 公開面零異動。
- [x] **測試完整覆蓋**：所有單元測試、整合測試、實機 E2E 與 meta 稽核 100% 通過，0 skipped / 0 `ResourceWarning`。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(core,dev): land Dev 2.0 release pipeline, Core R1-b readonly governance, and Active Living Spec (sub_06)
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_13_1140_core_v2_dev_toolchain_umbrella/sub_06_dev_release_and_active_spec` 驗證 100% Passed。
