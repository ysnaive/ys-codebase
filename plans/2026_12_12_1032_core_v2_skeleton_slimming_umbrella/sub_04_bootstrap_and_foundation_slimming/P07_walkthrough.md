# 成果展示與結案報告 (Walkthrough)

> 功能名稱：Bootstrap 組裝根與 Foundation 底座精簡瘦身（`sub_04`）  
> 建立日期：2026-12-13  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：完成 `2026_12_12_1032_core_v2_skeleton_slimming_umbrella` 第 4 刀（收官子計畫）：
  - **組裝根與 CLI 代理精簡（`FR-01`、`FR-02`）**：移除 `factory.py` 零呼叫端之 `_InternalKernelBuildTls` / `_InternalKernelBuildGuard`（含 4 處 `scope()`）；於 `surface/cli/entrypoint.py` 新增並於 `surface/cli/__init__.py` 公開匯出精簡 `CliDispatcherPort` Protocol，收窄 `CliKernelSession.dispatcher` 並移除 `_LazyCliDispatcherProxy` 22 個未使用轉發方法與 12 個未用匯入。
  - **底座與 Client 統一基本 Symlink / 拔除側車鎖與單例計數（`FR-03`、`FR-04`、`FR-05`）**：移除 `foundation/{primitives,__init__}.py` 之 `IO_REPARSE_TAG_SYMLINK`、`IO_REPARSE_TAG_MOUNT_POINT`、`is_disallowed_reparse_tag`；拔除 `observability.py` Win32 `ctypes` `LockFileEx`、`fcntl.flock`、`.lock` 側車鎖與 `O_NOFOLLOW`/`O_NONBLOCK` 樣板（保留基本 Symlink 與建目錄前既有祖先檢查、進程內 `RLock`、`O_APPEND` 與 `.tmp -> os.replace` 重試）；將 `profiler.py` `MemoryTrackingGuard` 簡化為實例級 `_started_by_self`（移除 `_TracemallocGuardState` 單例）並清理 `sdk/client.py` 與 `filesystem/fs/__init__.py:3` 殘留舊註解。
  - **主計畫四刀總收斂（`FR-06`）**：全 18 份 Active Living Specs 通過 Gate 0 1:1 核驗，同步刷新 `core_v2/handoff.md` 與 `core_v2/ROADMAP.md`；`sub_04` 本輪 `core_v2/` 淨刪 **477 行**，主計畫四刀相較 `archive/core-v2-hardened`（`572ecb92`）累計 60 檔淨刪 **11,279 行**（生產碼 `core` + `yscb.py` 由 93,121 降至 84,205 LOC；`yscb.py` 精簡 56.1%）。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/surface/cli/entrypoint.py` | Modify | 新增 `CliDispatcherPort` Protocol 並收窄 `CliKernelSession.dispatcher` |
| `core_v2/source/core/core/surface/cli/__init__.py` | Modify | 匯出 `CliDispatcherPort` 至 `__all__` |
| `core_v2/source/core/core/surface/bootstrap/factory.py` | Modify | 移除 `_InternalKernelBuildGuard`、精簡 `_LazyCliDispatcherProxy` 與清理 12 個未用匯入 |
| `core_v2/source/core/core/foundation/primitives.py` | Modify | 移除 `IO_REPARSE_TAG_*` 與 `is_disallowed_reparse_tag` |
| `core_v2/source/core/core/foundation/__init__.py` | Modify | 自 `__all__` 移除上述 3 個 reparse 符號 |
| `core_v2/source/core/core/foundation/observability.py` | Modify | 移除 Win32 `ctypes` `LockFileEx`、`.lock` 側車鎖與 `O_NOFOLLOW`/`O_NONBLOCK`，保留基本 Symlink + 進程內 `RLock` + 原子重試 |
| `core_v2/source/core/core/foundation/profiler.py` | Modify | 移除 `_TracemallocGuardState` 單例與 `.lock` 側車清理，改複用 `_is_symlink_path` |
| `core_v2/source/core/core/surface/sdk/client.py` | Modify | 改採基本 `os.path.islink` / `FILE_ATTRIBUTE_REPARSE_POINT` 與限額常規檔讀取，複用 `is_allowed_posix_root_symlink` |
| `core_v2/source/core/core/filesystem/fs/__init__.py` | Modify | 清理第 3 行過期之 `Win32 Reparse Tag/SDDL DACL` 模組 Docstring |
| `core_v2/sub_module_design/{foundation/foundation,filesystem/fs,surface/cli,surface/composition_and_bootstrap}.md` | Modify | 1:1 同步活規格簽名與行為不變量 |
| `core_v2/{handoff.md,ROADMAP.md}` | Modify | 更新全內核瘦身後實測 LOC、`Honest-but-Buggy` 憲法與 `archive/core-v2-hardened` Tag |
| `core_v2/tests/test_foundation_fs.py` | Modify | 移除已刪除符號測試並對齊 `MemoryTrackingGuard` 實例級所有權契約 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：**100%**（全 9 大驗證套件於 `-B` 與 `-O -B` 雙模皆一次全綠，`0 ResourceWarning`、`0 SyntaxWarning`：`gate0` 52.67s / 50.49s、`unplug` 11.28s / 15.64s、`foundation_fs` 3.56s / 3.59s、`vfs_storage_space` 20.94s / 20.39s、`metadata_packaging` 66.27s / 65.45s、`runtime_daemon` 45.47s / 56.45s、`surface_sdk` 10.83s / 11.36s、`surface_cli_e2e` 634.91s / 934.69s、`rc_e2e` 101.53s / 122.33s；補修 `fs/__init__.py:3` 後複測 `gate0` 亦全綠）；Pre-Code 與 Pre-UX 兩輪獨立唯讀盲審皆獲 `REVIEW_STATUS: PASSED`。
- **實機 UX / 人工驗證**：`UX-01` 經開發者檢閱 `sub_01`~`sub_04` 宏觀 Before/After Review 標定 `[測試通過]` 並授權總結案與 `commit`。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 已交付 | 追加 `sub_04` 與主計畫四刀總收斂摘要 |
| **中觀 (Meso)** | `core_v2/{handoff.md,ROADMAP.md}` | 已交付 | 刷新 6 域最新 LOC、`Honest-but-Buggy` 基線與歷史封存 Tag（1.x `docs/` 屬顯式排除） |
| **中觀 (Meso)** | `core_v2/sub_module_design/{foundation/foundation,filesystem/fs,surface/cli,surface/composition_and_bootstrap}.md` | 已交付 | 4 份受影響活規格與全 18 份 Active Living Specs 100% 通過 Gate 0 1:1 對齊 |
| **中觀 (Meso)** | `docs/<Category>/DESIGN_NOTES.md` | 免更 | 本計畫僅限 `core_v2/` 潔淨室，1.x `docs/` 嚴格零異動 |
| **微觀 (Micro)** | 受影響 `.py` 模組與 Public API Docstring | 已交付 | 同步清除 `O_NOFOLLOW`、側車 `.lock`、`SDDL DACL` 與 `_TracemallocGuardState` 過期註解 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack（1.x 主線與 `foundation/{proc,codec}.py` 零異動）。
- [x] **測試完整覆蓋**：全 9 大測試套件 `-B` / `-O -B` 雙模 100% 通過，無跳過或被破壞之斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
refactor(core-v2): slim bootstrap factory and foundation primitives (sub_04 & umbrella closeout)
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_12_1032_core_v2_skeleton_slimming_umbrella/sub_04_bootstrap_and_foundation_slimming` 驗證 100% Passed。
