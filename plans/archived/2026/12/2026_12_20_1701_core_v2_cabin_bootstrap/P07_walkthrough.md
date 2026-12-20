# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Core 2.0 艙內自舉整備（真實母倉鏡像佈局與原生 2.0 CLI 閉環）  
> 建立日期：2026-12-20  
> 所屬主計畫：無（獨立 Full Track 計畫）  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：
  1. **真實母倉鏡像與過渡檔歸納**：將 `core_v2/` 過渡期規格與治理工具（`ROADMAP.md`、`core_v2_wave2_addendum.md`、`R01_execution_orthogonal_research.md`、`handoff.md`、`sub_module_design/`、`verify_repo_meta.py`）集中歸納至 `core_v2/_meta/`，將 `core_v2/source/` 遷至 `core_v2/yscb/source/`，並落地 `"yscb_root": "./yscb"` 之 `core_v2/yscb.config.json`、`core_v2/yscb/config/core/{config.project.json,contribute.json}` 與託管 `core_v2/.gitignore`。
  2. **跨平台冪等艙內自舉與測試尋址解耦**：新增純標準庫 `core_v2/_meta/bootstrap_cabin.py`（停 Daemon → 冷種子 → 暖起 CLI 索引 → 真實 `dev build` → Zip-Slip 防護原子解包至 `.modules/`，版本未變不改寫 `yscb.config.json` 時間戳）與 `core_v2/_meta/README.md`；修正 `core/tests/{_paths.py,_boot.py}` 以向上定位含 `yscb.py` 之宿主目錄，徹底淘汰臨時 scratch runner；同步根目錄 `ys_codebase/config/core/contribute.json` 與 `.gitignore` 排除規則。
  3. **三項實機 Dogfooding 授權內核修復（`[P00:DR-06]`）**：
     - 根治 `virtiofs` SQLite WAL `SIGBUS`（`database.py` 唯讀池改採 `?mode=rw` + `PRAGMA query_only = ON`，OS 禁寫時回退 `?mode=ro`）；
     - 對齊 `core_v2/yscb.py:1507` `_is_installed_core_healthy()` 與 `matrix.py:2278`（允許 `X.Y.Z.build` 匹配同 triple 磁碟版號）；
     - 清算 `[TODO-39]`，全面移除 `equivalence_fn` 與 `compute_normalized_equivalence` 殘留死碼、同步 `sdk.md`/`runtime.md`/`ROADMAP.md` 並自 `plans/roadmap/TODO.md` 原子拔除銷帳。
  4. **Windows 實機跨平台驗證與 CRLF 修正**：於 Windows 原生 NTFS 驗證 `bootstrap_cabin.py` 建置產物與 Linux SHA-256 位元組一致，並修復 `test_vfs_storage_space.py:2907-2913` 缺 `newline="\n"` 導致之 Windows CRLF 失敗。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/_meta/{ROADMAP.md,core_v2_wave2_addendum.md,R01_execution_orthogonal_research.md,handoff.md,sub_module_design/,verify_repo_meta.py}` | Move / Modify | 集中歸納過渡期檔案；同步 `verify_repo_meta.py` 路徑與 Py3.11 掃描、`ROADMAP.md` §3.2/§4 與 `sdk.md`/`runtime.md` |
| `core_v2/yscb/source/{core,dev}/` | Move | 由 `core_v2/source/` 遷至 `core_v2/yscb/source/` 對齊 `"yscb_root": "./yscb"` |
| `core_v2/yscb.config.json`、`core_v2/.gitignore`、`core_v2/yscb/config/core/{config.project.json,contribute.json}` | New | 建立真實 2.0 鏡像宿主組態、自引用專案組態與受管 `.gitignore` |
| `core_v2/_meta/{bootstrap_cabin.py,README.md}` | New | 新增純標準庫跨平台冪等自舉腳本與 2.0 開發艙操作手冊 |
| `core_v2/yscb/source/core/core/filesystem/storage/database.py` | Modify | 唯讀池連線改用 `?mode=rw` + `PRAGMA query_only = ON`（OS 禁寫回退 `?mode=ro`）根治 `virtiofs` SIGBUS |
| `core_v2/yscb.py` | Modify | `_is_installed_core_healthy()` 對齊 `matrix.py:2278` 之 `@build` triple 比對 |
| `core_v2/yscb/source/core/core/{execution/runtime/contracts.py,surface/sdk/{declarative,client}.py,surface/bootstrap/system_module.py}` | Modify | 移除 `[TODO-39]` 殘留之 `equivalence_fn` 與 `compute_normalized_equivalence` 死碼 |
| `core_v2/yscb/source/core/tests/{_paths.py,_boot.py,test_vfs_storage_space.py,_cli_e2e_suite.py,test_surface_sdk.py,_runtime_daemon_suite.py,_harness.py}` | Modify | 向上定位 `yscb.py`、更新 UNC/唯讀拒寫與 Windows CRLF 測試、補 `@build` triple 回歸並清除 `equivalence_fn` 舊測 |
| `ys_codebase/config/core/contribute.json`、`.gitignore`、`plans/roadmap/TODO.md`、`CHANGELOG.md` | Modify | 對齊 1.x 隔離排除規則至 `core_v2/yscb/`、銷帳 `[TODO-39]` 並更新宏觀變更日誌 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：100% 通過（`-O -B -W error::ResourceWarning -W error::SyntaxWarning`）
  - `verify_repo_meta.py`：`[PASS]`（`--launcher` + 19 份活規格 1:1 對齊 + Py3.11 相容）
  - `core_v2/_meta/bootstrap_cabin.py` + `gitignore sync`：Linux (`virtiofs`) 與 Windows (NTFS) 雙端冷自舉與冪等重跑 100% 通過且 zip SHA-256 一致
  - `dev check dev`：`[PASS]`（`files=27, fails=0, warns=0`）；`contributes check`：`core(0)` / `dev(0)`
  - `dev test core --no-check`：`70/70 PASSED`；`core` 啟動器 E2E：`1/1 PASSED`；`dev test dev --all-scopes`：`55/55 PASSED`
- **實機 UX / 人工驗證**：`UX-01` 已獲開發者於 Windows 原生環境實機驗收 **`[測試通過]`**（`bootstrap_cabin.py`、`dev test core --no-check` 70/70 與 `verify_repo_meta.py` 全綠）。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 已更新 | 記錄本次 2.0 艙內自舉整備與三項授權內核修復摘要 |
| **中觀 (Meso)** | `core_v2/_meta/README.md`、`core_v2/_meta/ROADMAP.md` | 已交付 | 2.0 開發艙操作手冊與最新 `core_v2/yscb/` + `core_v2/_meta/` 拓撲（1.x `docs/` 依護欄維持零觸碰） |
| **中觀 (Meso)** | `core_v2/_meta/sub_module_design/{surface/sdk.md,execution/runtime.md}` | 已對齊 | 同步移除 `equivalence_fn` / `compute_normalized_equivalence` 並更新模組路徑，通過 1:1 AST 稽核 |
| **中觀 (Meso)** | `docs/<Category>/DESIGN_NOTES.md` | 免更 | 1.x `docs/` 維持零觸碰護欄；2.0 跨平台細節已記錄於 `README.md` 與源碼 Why-Comment |
| **微觀 (Micro)** | `bootstrap_cabin.py`、`database.py`、`_paths.py`、`_boot.py` | 已對齊 | Public 函式 Docstring 與 Why-Driven 註解齊備，通過 Pre-UX 盲審修正複驗 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack（已清除 Pre-UX 盲審指出之冗餘 `check_ok` 參數與 `[TODO-39]` 死碼）。
- [x] **測試完整覆蓋**：所有單元測試與整合測試 100% 通過，無跳過或被破壞之斷言，工作區無未忽略之運行期殘留。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
refactor(core-v2): mirror host cabin layout (core_v2/yscb + _meta), fix virtiofs WAL SIGBUS & @build check, and purge TODO-39
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_20_1701_core_v2_cabin_bootstrap` 驗證 100% Passed。
