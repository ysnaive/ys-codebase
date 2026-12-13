# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Bootstrap 組裝根與 Foundation 底座精簡瘦身（`sub_04`）  
> 建立日期：2026-12-13  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：開啟 `sub04`（承接主計畫第 4 刀），確認 5 項瘦身與收尾決策全採推薦方案，並執行 `/auto` 推進至 P06 驗收守門。
- **核心目標**：依 `AGENTS.md` §4 `Honest-but-Buggy` 威脅模型憲法，移除 `surface/bootstrap/factory.py` 之死守衛與冗餘 CLI 轉發樣板，清除 `foundation/{primitives,observability,profiler}.py` 與 `surface/sdk/client.py` 殘留之細分 Windows Reparse 標籤、祖先鏈 Symlink TOCTOU、日誌跨進程 Win32 `ctypes` `.lock` 側車鎖與 `MemoryTrackingGuard` 全進程單例引用計數，完成 18 份 Active Living Specs 1:1 對齊驗證，並同步更新 `core_v2/handoff.md` 與 `core_v2/ROADMAP.md` 準備主計畫總結案。
- **既有組件復用與查重 (Reuse Discovery)**：`sub_02` 已於 `filesystem/fs/atomic.py` 收斂 `is_symlink_or_reparse` 為基本 `os.path.islink` + `FILE_ATTRIBUTE_REPARSE_POINT`；本次將 `observability.py`、`profiler.py` 與 `sdk/client.py` 對齊同一基準並移除冗餘 `is_disallowed_reparse_tag` 雙軌。`CliKernelSession.dispatcher` 僅於 `cli/entrypoint.py` 呼叫 `.invoke(...)`（另 1 處 E2E 檢驗 `active_turn_count`/`drain_teardown_diagnostics`），抽出精簡 `CliDispatcherPort` Protocol 取代 22 個未使用轉發方法。
- **邊界排除 (Explicitly Excluded)**：
  1. 顯式不動 `foundation/proc.py`（Win32 Job Object / POSIX PGID 進程樹回收為 Tier 1 零孤兒功能可靠性，非敵對防禦）。
  2. 顯式保留 `foundation/codec.py` 核心 `DataclassCodec` / `SchemaExporter` 引擎與 `foundation/primitives.py` 公開 `require_pure_*` / `require_typed_*` 邊界校驗輔助函式（不做 56 檔 848 處全倉掃蕩）。
  3. 顯式保留 macOS 必需之 `is_allowed_posix_root_symlink` / `normalize_posix_root_alias`、基本單層 `is_symlink()` 防誤操作檢查與 `LogRotator` 進程內 `RLock` + `.tmp -> os.replace` 原子輪替。
  4. 嚴禁觸及 1.x 主線（`ys_codebase/source/**`、`docs/**`、`.vscode/settings.json`）、Wave 1.3（`dev 2.0`）及 `sub_01`~`sub_03` 已完成模組（`sdk/client.py` 僅限對齊移除 `is_disallowed_reparse_tag` 與複用 `is_allowed_posix_root_symlink` 簡化重複輔助）。
- **架構影響範圍**：`core_v2/source/core/core/surface/{bootstrap/factory.py,cli/entrypoint.py,cli/__init__.py,sdk/client.py}`、`core_v2/source/core/core/foundation/{__init__.py,primitives.py,observability.py,profiler.py}`、對應活規格 `core_v2/sub_module_design/{foundation/foundation.md,filesystem/fs.md,surface/cli.md,surface/composition_and_bootstrap.md}`、總覽文檔 `core_v2/{handoff.md,ROADMAP.md}` 與測試 `core_v2/tests/{test_foundation_fs.py,test_surface_cli_e2e.py}`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `factory.py` 死守衛與 CLI 代理瘦身**：移除零呼叫端之 `_InternalKernelBuildTls` / `_InternalKernelBuildGuard`（含 4 處 `with` 包裹）；於 `surface/cli/entrypoint.py` 定義精簡 `CliDispatcherPort` Protocol（涵蓋 `invoke`、`active_turn_count`、`drain_teardown_diagnostics`）供 `CliKernelSession.dispatcher` 型別化，拔除 `_LazyCliDispatcherProxy` 其餘 ~22 個未被 CLI 使用的轉發方法；`_LazySdkKernelPort` 因實現 `SystemKernelPort` Protocol 維持不變。
- **[P00:DR-02] 移除 `is_disallowed_reparse_tag` 與祖先鏈 Symlink TOCTOU**：自 `foundation/primitives.py` 與 `foundation/__init__.py` 移除 `IO_REPARSE_TAG_SYMLINK`、`IO_REPARSE_TAG_MOUNT_POINT` 與 `is_disallowed_reparse_tag`；將 `observability.py`、`profiler.py` 與 `sdk/client.py` 之細分重解析標籤、逐層祖先 `os.lstat` 與 `O_NOFOLLOW | O_NONBLOCK` 簡化為基本單層 `is_symlink()` / `FILE_ATTRIBUTE_REPARSE_POINT` + `HostPath` 邊界檢查，保留 `is_allowed_posix_root_symlink` / `normalize_posix_root_alias`。
- **[P00:DR-03] `LogRotator` 拔除跨進程 `.lock` 側車鎖與 Win32 `ctypes`**：移除 `observability.py` 中 Win32 `ctypes` `LockFileEx`/`UnlockFileEx`/`_ObsOverlapped`、`fcntl.flock`、`_cross_process_log_lock` 及 `.lock` 旁路檔管理，同步簡化 `profiler.py` `_unlink_log_and_sidecars`；保留進程內 `self._lock` (`RLock`)、`O_APPEND` 追加、`.tmp -> os.replace` 重試與 fail-open 遙測語意。
- **[P00:DR-04] `MemoryTrackingGuard` 去單例與 `require_pure_*` 保守邊界**：拔除 `profiler.py` `_TracemallocGuardState` 全進程單例引用計數，將 `MemoryTrackingGuard` 簡化為實例級 `_started_by_self` 冪等守衛（保留外部既有 `tracemalloc` 不誤關）；保留 `primitives.py` `require_pure_*` / `require_typed_*` 輔助函式，不做全倉 56 檔批次移除，僅清理本次異動檔案內顯見冗餘之內部重驗。
- **[P00:DR-05] 活規格 1:1 對齊與主計畫收尾**：同步更新受影響之 Active Living Specs 並驗證全 18 份規格通過 `Gate 0`；更新 `core_v2/handoff.md` 與 `core_v2/ROADMAP.md` 反映瘦身後最新 LOC、`Honest-but-Buggy` 憲法與 `archive/core-v2-hardened` 基線；待 P06 驗收通過後於 P07 同步將主計畫 `umbrella_overview.md` 結案。

---

## 3. 開放議題與確認紀錄

- 開發者於 2026-12-13 明確回覆「全推薦，`/auto`」，五項決策全數鎖定 `Confirmed`，直接進入 `/auto` 連續推進軌至 P06 驗證 Checkpoint。
