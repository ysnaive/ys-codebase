# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Core 2.0 下游解鎖、運行時加固與結構純化 (`sub_07_core_hardening_and_refactor`)  
> 建立日期：2026-12-21  
> 所屬主計畫：`2026_12_20_1805_ast_v2_engine`  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：
  - **結構純化**：放寬 Gate 0 同檔友元規則並清除 9 處同檔 `WeakKeyDictionary`（淨刪 304 行）；將 Domain 3 (`metadata/contributes`) 28 個 Runtime/Surface 後門遷回 `surface/sdk` 與 `execution/runtime`（再清 5 組 `WeakKeyDict`/`WeakSet`）並修復 `YscbClient` 延遲註冊；將 `system_module.py`（4,844L）拆為 6 檔、`factory.py`（4,583L）拆為 5 檔，全檔 `<= 1,488` 行。
  - **下游硬阻斷清零**：解鎖 SQLite FTS5 (`data_version`)、Config 僅遮機敏 `local` 欄位與 Schema defaults 墊底、開放同工作區聯集空間與 `config://` 可見性及跨空間 `core.space.scan`、`core.compile_contracts` 子進程直接編譯磁碟 `source/core/`。
  - **運行時與跨平台加固**：Daemon Watcher 預設改 `1.0s` + 前景讓步 + 忽略清單（含 `yscb_root`）、`SpaceScanner.patch_paths` 實現新檔／多入口／聯集空間真 $O(k)$ 增量、移植 v1 `spawn_probe.json` 實證回收偵測與 `WorkerMemoryHealthMonitor` 空閒膨脹回收、補 `YSCB_AGENT_MODEL` / `ScopedVfs` `+x` / `BOOTSTRAP_PROTOCOL_VERSION` 實檢 / OS 語系偵測 / `daemon start --ttl` / 新進程 `core` 自遷移 / `_NoSymlinkEnvBuilder`。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/core/core/surface/bootstrap/*.py` | New / Modify | 12 檔模組化拆分、聯集空間/`space.scan`、子進程契約編譯、新進程 `core` 遷移、`--ttl` |
| `core_v2/yscb/source/core/core/metadata/{contributes,config}/*.py` | Modify | 遷出 Domain 3 後門、Config 機敏遮蔽/預設層/OS 語系偵測 |
| `core_v2/yscb/source/core/core/execution/{runtime,daemon}/*.py` | New / Modify | 承接跨區 TLS/Locale Dialect、新增 `spawn_probe.py`、`WorkerMemoryHealthMonitor`、1.0s 輪詢與前景讓步 |
| `core_v2/yscb/source/core/core/filesystem/{fs,vfs,storage,space}/*.py` | Modify | FTS5 `data_version`、`executable` 參數、Watcher 忽略清單、真 $O(k)$ `patch_paths`、清除 5 處 `WeakKeyDict` |
| `core_v2/yscb/source/core/core/{foundation,packaging,surface/{sdk,cli}}/*.py` & `core_v2/yscb.py` | Modify | `HostMemorySnapshot`/`read_pid_rss_kb`/`read_host_locale_env`、`YSCB_AGENT_MODEL`、`_NoSymlinkEnvBuilder`、`BOOTSTRAP_PROTOCOL_VERSION` 實檢、`YscbClient` 修復 |
| `core_v2/_meta/sub_module_design/**/*.md` & `core_v2/yscb/source/core/tests/*.py` | Modify | 同步 8 份活規格 1:1 校驗與補齊全量回歸測試 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：`verify_repo_meta.py` 100% PASS；`core_v2/` 實機 Gate 0 (`test_core_architecture`) 9/9 PASS；`dev build core` → `install core@build` → 二次 `dev build core` 全綠；核心回歸套件與 11 項新舊探針 100% PASS（0 ResourceWarning）。
- **實機 UX / 人工驗證**：`UX-01` 依特別授權併入 `sub_09 P06` Windows 原生 NTFS 總驗收。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 免更 | 1.x 零觸碰紅線 |
| **中觀 (Meso)** | `core_v2/_meta/sub_module_design/**/*.md` | 已交付 | 8 份 2.0 活規格 1:1 AST 與執行期雙向對齊 |
| **中觀 (Meso)** | `docs/` | 免更 | 1.x 零觸碰紅線 |
| **中觀 (Meso)** | `plans/.../sub_07/P01-05_auto.md` | 已交付 | 記錄全部決策與偏差 |
| **微觀 (Micro)** | 源碼 Public API / 函式註解 | 已交付 | 新增子模組與公開介面皆具完整 Docstring |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack。
- [x] **測試完整覆蓋**：所有新增與回歸測試 100% 通過，無跳過或被破壞之斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
refactor(core-v2): harden Core 2.0 downstream contracts, runtime guards, and bootstrap modularity (sub_07)
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify --dir 2026_12_20_1805_ast_v2_engine/sub_07_core_hardening_and_refactor` 驗證 100% Passed。
