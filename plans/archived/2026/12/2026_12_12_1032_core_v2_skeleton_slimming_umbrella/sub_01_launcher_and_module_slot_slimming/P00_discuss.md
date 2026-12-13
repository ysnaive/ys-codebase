# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 啟動器與模組載入器瘦身（第 1 刀：`yscb.py` + `module_slot.py`）  
> 建立日期：2026-12-12  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Confirmed  
> 模型：Gemini 4 Neon (High)  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依主計畫 [umbrella_overview.md](../umbrella_overview.md) 執行第 1 刀瘦身：於 `archive/core-v2-hardened`（`572ecb92`）歷史基線封存後，收斂威脅模型為 `Honest-but-Buggy`，大幅瘦身 `core_v2/yscb.py`（現 5,081 LOC）與 `core_v2/source/core/core/execution/runtime/module_slot.py`（現 3,674 LOC），移除 CPython import / thread 攔截黑魔法與敵對級網路／檔案系統微觀防禦，同步清理對應活規格與過度防禦測試。
- **核心目標**：
  1. **`core_v2/yscb.py` 瘦身（5,081 $\to$ ~1,500–2,000 LOC）**：100% 保留純標準庫啟動器、雙原語（`init` / `self-update` + 非互動 `--allow-bootstrap-mutation` 守門）、缺失 `.modules/core` 確定性還原（含 `pruned` 同三元組補位、鏡像持久化、SHA-256/CRC/Zip Slip/`*.tmpl` 部署）與 100% 委派 `core.surface.cli.main(...)`；拔除多租戶敵對防禦（IP-tier / NAT64 SSRF Pinned Socket 堆疊、`%3A` / 詞法 UNC 同源檢核、`.xchg`+inode 四鎖、逐段 symlink TOCTOU 檢核與 Windows 鎖檔原地多步同步回退引擎）。
  2. **`module_slot.py` 瘦身（3,674 $\to$ ~1,000–1,400 LOC）與全倉控制面呼叫者守門清理**：100% 保留 `_ScopedModuleFinder`（標準 `sys.meta_path` `MetaPathFinder`）、`ProtectedModuleLoader`（`create_module()` / 唯一具象 `Module` 子類自動探索、`cleanup_package`）、模組局部 `yscb.<mod>.sdk` 虛擬契約命名空間解析（含直接依賴 DAG 門禁、循環阻斷與反向依賴熱重載連動）與 `LocalModuleSlotRegistry` 生命週期狀態機；**全面拔除**全域 Monkey-Patching（`builtins.__import__`、`importlib.__import__`、`_frozen_importlib.__import__`、`_frozen_importlib._gcd_import`、`importlib.import_module`、`importlib.util.find_spec`、`importlib.reload`、`PathFinder.find_spec`、`threading.Thread.start`、`_thread.start_new_thread`）、`sys._getframe` 堆疊幀掃描與執行期宿主控制面調用者守門。
  3. **活規格與測試同步減法**：同步更新 `execution/runtime.md`、`execution/rpc.md`、`surface/composition_and_bootstrap.md`，刪除不再適用之敵對防禦測試與 Gate 0 專用豁免，維持 `-B` 與 `-O -B` 雙模 0 `ResourceWarning` / 0 `SyntaxWarning` 全綠。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 復用既有 `_ScopedModuleFinder`、`ProtectedModuleLoader`、`LocalModuleSlotRegistry`、`_StepTaskContext` 公開介面（不破壞 `core.surface.sdk` / `sdk.advanced` 與 `WorkspaceKernelFactory` 主流程）。
  - `yscb.py` 鎖定與原子寫入收斂為標準跨平台檔案鎖（Windows `msvcrt.locking` / POSIX `fcntl.flock`）與單純 `.tmp -> os.replace` / `backup -> swap -> rollback`。
- **邊界排除 (Explicitly Excluded)**：
  - 不觸及 `sub_02`（`metadata/`、`packaging/`、`filesystem/`、`system_module.py` 路徑遮蔽）、`sub_03`（Daemon 交棒 / `StepFlight` / `rpc/channel.py` 狀態機，惟移除僅為 `module_slot` 服務之 `_RpcHostSurfaceGuard` / `register_rpc_host_surface_guard` 死鉤子）、`sub_04`（`factory.py` / `foundation/`）。
  - 不改動 1.x 主線（`ys_codebase/source/**`、`docs/**`、`.vscode/settings.json`），不異動 `@on_event(..., background_only=True)` 與 `core.env.list` `site_packages_uris`。
  - 跨模組匯入合規靜態審查明確移交 Wave 1.3 `dev check 2.0`（AST 守門），本子計畫不於 `core` 實作靜態掃描。
- **架構影響範圍**：
  - `core_v2/yscb.py`
  - `core_v2/source/core/core/execution/runtime/{module_slot.py, __init__.py, dispatcher.py, worker_pool.py, worker_entry.py}`
  - `core_v2/source/core/core/execution/rpc/{channel.py, __init__.py}`（僅拔除 `_RpcHostSurfaceGuard` / `register_rpc_host_surface_guard` 及其呼叫點）
  - `core_v2/source/core/core/execution/daemon/service.py`（僅拔除 `assert_kernel_or_host_control_caller` 匯入與呼叫點）
  - `core_v2/source/core/core/surface/{bootstrap/factory.py, bootstrap/system_module.py, cli/approval.py, cli/entrypoint.py, sdk/client.py}`（僅拔除 `assert_privileged_host_surface_allowed` 匯入與呼叫點）
  - `core_v2/sub_module_design/{execution/runtime.md, execution/rpc.md, surface/composition_and_bootstrap.md}`
  - `core_v2/tests/{test_gate0.py, test_runtime_daemon.py, test_surface_cli_e2e.py, test_surface_sdk.py}`

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `Honest-but-Buggy` 憲法鎖定（含盲審護欄）**：
  - 本子計畫（含後續 Pre-Code / Pre-UX 審查）嚴格以 `Honest-but-Buggy` 為唯一安全基準：防善意但有 Bug 之模組與 AI 誤操作（如 Zip Slip、`..` 路徑逃逸、SHA-256 校驗、非互動 `--allow-bootstrap-mutation` 守門、確定性 `core` 版本還原、直接依賴 `yscb.<mod>.sdk` DAG 檢查）；**明確不防**同進程惡意模組提權、敵對 symlink TOCTOU、NAT64/IPv6 SSRF、詞法 UNC 偽裝、孤立 UTF-16 surrogate 毒害、或繞過 `builtins.__import__` 呼叫內部控制面。
- **[P00:DR-02] `module_slot.py` 零全域 Monkey-Patch 設計**：
  - 保留 `sys.meta_path` 首位標準 `_ScopedModuleFinder`，並僅於 `_ScopedSourceLoader.exec_module` 對該模組自身 `module.__dict__["__builtins__"]["__import__"]` 注入輕量局部轉發器（處理 `yscb.<mod>.sdk` 虛擬命名空間解析與模組目錄內同級 sibling 匯入）；**完全禁止**覆寫全域 `builtins.__import__`、`importlib.*`、`_frozen_importlib.*`、`PathFinder.find_spec`、`threading.Thread.start` 或 `_thread.start_new_thread`，且 `module_slot.py` 內達成 **0 處 `sys._getframe` 呼叫**。
- **[P00:DR-03] 宿主控制面呼叫者守門全量拔除（含無主 RPC 鉤子）**：
  - 移除 `assert_kernel_or_host_control_caller`、`assert_privileged_host_surface_allowed`、`activate_worker_process_host_guard`、`worker_rpc_thread_guard_scope` 及其於 `daemon` / `runtime` / `surface` 之所有呼叫點；同步移除 `core.execution.rpc` 中僅供該守門註冊之 `_RpcHostSurfaceGuard` 與 `register_rpc_host_surface_guard`，避免跨子計畫殘留死鉤子，並同步更新 `runtime.md` 與 `rpc.md` 公開簽名快照以滿足 Gate 0 1:1 校驗。
- **[P00:DR-04] `core_v2/yscb.py` 網路、鎖定與部署引擎收斂**：
  - HTTP(S) 下載改用標準 `urllib.request.build_opener`（僅檢核 `http`/`https` scheme、重定向次數上限與位元組大小上限），移除 `_PinnedHttp*` / `_HttpTierBudget` / IP 層級分類器。
  - 排他鎖改採單一標準跨平台檔案鎖（`msvcrt.locking` / `fcntl.flock`），移除 `.xchg` + inode 檢驗四鎖與逐段 symlink TOCTOU 走訪；本地路徑僅作基本 `Path.resolve()`、`is_symlink()` 與 Zip Slip / `..` 防護。
  - `.modules/core` 部署改採單純 staging 解壓 + `target -> backup` / `staging -> target` 替換與失敗回滾（Windows `PermissionError` 短暫重試），移除 450 行原地逐檔同步回退引擎。
- **[P00:DR-05] 測試同步減法原則**：
  - 遵循 `testing-sop` 鐵律 4，同步刪除專測「同進程控制面越獄 / import hook 繞過 / thread hook 繼承 / NAT64 SSRF / `.xchg` 四鎖 / Windows 原地逐檔回退 / `%3A` UNC 偽裝」之敵對防禦測試案例與 `test_gate0.py` 之 `frozen_mod._gcd_import` 豁免，絕不放寬有效業務斷言或留存無效測試墓碑。

---

## 3. 開放議題與確認紀錄

- [x] `archive/core-v2-hardened` 歷史基線標籤已於 `572ecb92` 建立完成。
- [x] 開發者已確認上述 `sub_01` 討論規格與 `[P00:DR-01]` ~ `[P00:DR-05]` 邊界並啟動 `/auto` 推進實作與驗證。
