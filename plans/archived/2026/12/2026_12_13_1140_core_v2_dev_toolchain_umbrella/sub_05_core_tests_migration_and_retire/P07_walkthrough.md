# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Core 2.0 測試套件全面拆細遷入 `core/tests/`、修復 `TODO-38` 與除役 `core_v2/tests/` (`sub_05_core_tests_migration_and_retire`)  
> 建立日期：2026-12-19  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：
  1. **修復並上提核銷 `TODO-38`**：於 `core_v2/source/core/core/foundation/observability.py` 以純標準庫 `_advisory_log_lock`（Win32 `msvcrt.LK_NBLCK` / POSIX `fcntl.flock`，`<log>.rot.lock` 永不 `unlink`、零 `ctypes`、單向鎖序與鎖內尾端換行重檢）消除 `LogRotator` Windows 跨進程並發輪替競態，並已將 `TODO-38` 自 `plans/roadmap/TODO.md` 原子拔除遷入 `todo.md` 核銷。
  2. **`dev` 沙盒複製與 Windows `MAX_PATH` 優化**：`sandbox_provisioner.copy_vfs_tree` 新增選填 `skip_top_dirs`（複製依賴模組時略過頂層 `tests/`，保留受測模組自身 `tests/`）；`LogicalTestFixture.setUp` 縮短 `temp_dir` 前綴為 `t_<crc32_8>_` 消除 `WinError 267`。
  3. **Core 測試全面拆細自舉遷入與舊資產除役**：將 9 套舊測試拆細為 `core_v2/source/core/tests/`（23 支 `.py`，113 支 `test_*` + 4 Auto-Contract = **117 支**，零直繼 `unittest.TestCase`），並依日常／全量分軌將 `test_metadata_packaging.py` 7 支重型 HTTP／子進程／`.venv`／boundary 測試標記 `@e2e_test` 移出日常回歸（日常 `62` 支：`4 Contract + 58 Logical`、`0 E2E`；全量 `E2E` `55` 支）；抽出獨立 `core_v2/verify_repo_meta.py`（`1,411` 行，活規格 1:1 對齊暫留至 2.0 文檔轉正／`sub_06`，`yscb.py` pure-stdlib 稽核長留）；正式物理刪除 `core_v2/tests/` 與 `core_v2/verify_execution_live.py`。
  4. **預存死碼與舊路徑參照清理**：移除 `_harness.py` 既有 3 個未引用符號（`CoordProbeOut`、`SingleProbeProvider`、`drain_teardown_until`）與 4 個遺留未用匯入，並更新 `core_v2/{ROADMAP,handoff}.md` 與 `sub_module_design/execution/{daemon,event,lifecycle,rpc}.md` 舊入口文字參照。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/foundation/observability.py` | Modify | 新增純 stdlib `_advisory_log_lock`、Win32/POSIX 非阻塞重試與鎖內換行重檢，修復 `TODO-38` |
| `core_v2/source/dev/dev/sandbox_provisioner.py` | Modify | `copy_vfs_tree` 新增 `skip_top_dirs`，複製依賴模組時略過頂層 `tests/` |
| `core_v2/source/dev/dev/testing/fixtures.py` | Modify | `LogicalTestFixture.setUp` 縮短 `temp_dir` 前綴為 `t_<crc32_8>_` 避開 Windows `MAX_PATH` |
| `core_v2/source/dev/tests/test_runner.py` | Modify | 新增 `test_provision_dependency_skips_tests_dir` |
| `core_v2/source/core/tests/*.py`（23 檔） | New | 遷入並拆細全部 Core 測試為 `dev.testing` `test_*`（113 支 + 4 Auto-Contract = 117 支），含獨立 `_boot.py` 入口與 `test_core_architecture.py`；清理舊單體入口死碼與 `_harness.py` 預存未用符號 |
| `core_v2/verify_repo_meta.py` | New | 獨立倉庫級稽核（`--launcher` 長留 + `--living-specs` 暫留，1,411 行，零 `core_v2/tests/` 耦合） |
| `core_v2/tests/**` & `core_v2/verify_execution_live.py`（13 檔） | Delete | 全數遷入驗證通過後正式除役 |
| `core_v2/sub_module_design/foundation/foundation.md` | Modify | 同步 `LogRotator` 純標準庫跨進程互斥鎖描述（L968） |
| `core_v2/ROADMAP.md`, `core_v2/handoff.md`, `core_v2/sub_module_design/execution/{daemon,event,lifecycle,rpc}.md` | Modify | 更新舊 `verify_execution_live.py` / `core_v2/tests/` 參照為 `source/core/tests/` 與 `verify_repo_meta.py` |
| `plans/roadmap/TODO.md` | Modify | 透過 `todo promote` 原子拔除 `TODO-38`（`最後分配編號` 維持 `38`） |
| `plans/.../sub_05_core_tests_migration_and_retire/*` | New / Modify | `P00_discuss.md`、`P01-05_auto.md`、`P06_test_plan.md`、`P07_walkthrough.md`、`todo.md`、`changelog.md` |
| `plans/.../umbrella_overview.md`, `CHANGELOG.md` | Modify | 同步 `sub_05` `Completed`、里程碑 4 完成與變更歷史 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：
  - `LogRotator` 跨進程並發壓測：`15/15 PASSED`；`test_foundation_fs` `11/11 PASSED`。
  - Core 全量分批實證：**`117/117 PASSED`**（`0 failed, 0 errors, 0 skipped, 0 ResourceWarning`）。
  - Core 日常回歸（`dev test core --no-check`）：`list_daily` 確認 **`62` 支**（`4 Contract + 58 Logical`, `0 E2E`），實測 **`62/62 PASSED`（`54.02s`）**。
  - `test_metadata_packaging --all-scopes`：**`16/16 PASSED`（`69.44s`）**（含 7 支新標 `@e2e_test` 重型測試）。
  - `verify_repo_meta.py`：**`PASS`**（`launcher pure-stdlib` + `living-spec 1:1 parity`）。
  - `dev check core`：`tests/ hits: 0`；`dev test dev --all-scopes`：**`44/44 PASSED`（`159.75s`）**。
  - 靜態掃描與盲審：24 支新測＋元稽核檔 AST/`symtable` `Issues=0`；第六輪零錨定冷眼盲審獲 **`REVIEW_STATUS: PASSED`**（第四輪捕獲之 `test_foundation_fs.py:2022` POSIX `CORE_SRC_ROOT` 缺匯入與第五輪捕獲之 `_rc_e2e_suite.py` 舊入口死碼均已修復覆驗）。
- **實機 UX / 人工驗證**：`UX-01` 標記為 **`[跳過/免測]`**（開發者指示直接結案並 commit）。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 已更新 | 同步 `sub_05 (Completed)` 亮點與驗證數據 |
| **中觀 (Meso)** | `docs/core/README.md` | 免更 | 1.x 文檔禁止異動 |
| **中觀 (Meso)** | `core_v2/sub_module_design/{foundation/foundation,execution/{daemon,event,lifecycle,rpc}}.md` | 已更新 | 同步 `LogRotator` 跨進程鎖與舊測試入口參照 |
| **中觀 (Meso)** | `core_v2/{ROADMAP,handoff}.md` | 已更新 | 對齊 `source/core/tests/` 與 `verify_repo_meta.py` |
| **中觀 (Meso)** | `docs/core/DESIGN_NOTES.md` | 免更 | 1.x 文檔禁止異動 |
| **微觀 (Micro)** | 源碼 Public API / 函式註解 | 已更新 | 同步 `_advisory_log_lock`、`_rotate_history_files_locked`、`_append_internal` 與 `copy_vfs_tree` Docstrings |

### 4.2 品質與清理檢核
- [x] **代碼清理**：已清除 6 檔舊單體入口死碼、`_harness.py` 3 個預存未用符號、14+ 個遺留未用匯入、`verify_repo_meta.py` 46 個不可達符號與重複 `sys.path.insert`；無敷衍 hack、無 `ResourceWarning`。
- [x] **測試完整覆蓋**：117 支 Core 測試與 44 支 Dev 測試全綠，零放寬既有斷言（`LogRotator` 斷言完全保留）。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
refactor(core,dev): migrate core tests to self-hosted framework, fix TODO-38 LogRotator race, and retire core_v2/tests
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：將實機執行 `python yscb.py agents-workflow plan verify` 驗證 `sub_05` 與父計畫均 100% Passed。
