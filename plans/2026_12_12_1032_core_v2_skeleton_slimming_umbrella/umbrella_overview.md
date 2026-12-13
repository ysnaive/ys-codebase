# 分類型主計畫總覽 (Umbrella Overview)

> 計畫名稱：Core 2.0 精簡骨架瘦身與威脅模型收斂重構  
> 建立日期：2026-12-12  
> 計畫狀態：Completed  
> Umbrella 模式：Pre-planned (預先規劃型)  
> 模型：Gemini 4 Neon (High)  
> 模板版本：v1.2  

---

## 1. 主計畫願景與目標 (Vision & Goals)

- **核心願景**：
  - 在 **Core 2.0 全部核心業務能力 100% 不變**的前提下，將內核威脅模型由「防敵對本機惡意攻擊者（多租戶沙盒等級）」正式收斂為 **「防善意但有 Bug 的模組與 AI 誤操作（Honest-but-Buggy）」**。
  - 系統性移除多輪 AI 盲審疊加之過重防禦與 CPython / Win32 黑魔法，將 `core_v2` 生產代碼由當前 ~92.6k LOC（`core` 87.6k + `yscb.py` 5.1k）大幅瘦身回單人可完整掌控之精簡骨架（預估可減少 ~2.5 萬～3.5 萬行生產碼與對應之 ~1.5 萬～2 萬行過度防禦測試），未來實際遇到邊界問題再按需精準補回。
- **架構邊界**：
  - **前置歷史保險**：動刀 `sub_01` 前先為完整加固基線建立只讀 Git Tag（`archive/core-v2-hardened`），完整留存既有極端防禦實作供日後查閱復用。
  - **威脅模型憲法鎖定**：本主計畫下所有子計畫之實作與 Blind Reviewer 審查一律以 `Honest-but-Buggy` 為唯一安全基準，嚴禁以敵對同機提權、惡意 symlink TOCTOU、NAT64 SSRF 或同進程 import 越獄為由退件或回填已移除之防禦層。
  - **業務骨架 100% 保留**：維持 6 大正交功能域邊界、`core.surface.sdk` / `sdk.advanced` 公開契約、`yscb.<mod>.sdk` 模組公開契約載入、Tier 0/1 不可變雜湊 `.venv` 池、SQLite WAL MVCC、15 協議 VFS 與 `/readonly` 保護、2×2 組態與 `Contributes 2.0`、CLI 5 層 `CallerMode` + `--approve=<token>` + `HelpRenderer`、Daemon 熱派發與 `@on_event(..., background_only=True)`。
  - **顯式排除**：本主計畫不涉及 Wave 1.3（`dev 2.0`）實作、Wave 2/3 下游模組移植，亦不改動 1.x 主線（`ys_codebase/source/**`、`docs/**`、`.vscode/settings.json`）；由 `module_slot.py` 移出之跨模組匯入合規檢查改交由 Wave 1.3 `dev check 2.0` 靜態 AST 守門承接。

---

## 2. 子計畫拆分與執行矩陣 (Sub-Plan Breakdown)

| 子計畫編號 | 子計畫目錄名稱 | 分流層級 | 當前狀態 | 核心範疇說明 |
| :---: | :--- | :---: | :---: | :--- |
| **sub_01** | `sub_01_launcher_and_module_slot_slimming` | Full Track | `Completed` | **第 1 刀（最高 CP 值）**：建立 `archive/core-v2-hardened` Tag；瘦身 `core_v2/yscb.py`（5,081 $\to$ 2,233 LOC，拔除 `.xchg`+inode 四鎖、NAT64 SSRF、`%3A` 特殊 URI、Windows 鎖檔原地多步回退、逐段 symlink TOCTOU）與 `execution/runtime/module_slot.py`（3,679 $\to$ 2,352 LOC，0 `sys._getframe` / 0 全域 monkey-patch，保留 `_ScopedModuleFinder` 與 `yscb.<mod>.sdk`，拔除攔截 `builtins.__import__`/`_frozen_importlib`、Stack Frame 掃描與執行期宿主控制面調用者守門），同步更新對應活規格與測試（淨刪 5,166 行）。 |
| **sub_02** | `sub_02_micro_security_defense_slimming` | Full Track | `Completed` | **第 2 刀（消除知識盲區）**：依 `Honest-but-Buggy` 基準瘦身 `metadata/{config,contributes}`、`packaging/installer/{provider,update_checker}`、`filesystem/{fs,vfs}` 與 `surface/bootstrap/system_module.py`：拔除 911 行正則 ReDoS 代數分析器、全套詞法 UNC 預檢、600 行 NAT64/IP-tier SSRF Pinned Socket、Win32 `ctypes` DACL（改標準 POSIX `0o700`/`0o600`）、局部 Surrogate 輔助與 `skip_non_utf8`、四維配額 tree import 與同倉實體路徑遮蔽（嚴格保留跨倉隔離與 `site_packages_uris`），同步更新活規格與測試（淨刪 3,023 行；`is_disallowed_reparse_tag` 留待 `sub_04`）。 |
| **sub_03** | `sub_03_runtime_daemon_concurrency_slimming` | Full Track | `Completed` | **第 3 刀（降狀態機認知負擔）**：精簡 `execution/{runtime,daemon,rpc}` 與 `filesystem/fs/lock.py` 過重併發特例：將 Daemon `core` 變更自重啟交棒（`handoff_lease.json`）簡化為安全停機退出、由下次 CLI `auto_spawn` 自動拉起新版（並將 `core_sig_cache.json` 簡化為純記憶體內容 SHA-256 快照含 `manifest.json` 預設欄位正規化）；移除 `ConcurrencyMode.COALESCE` 與整套 `StepFlight`/`CoordinatorPort`/`COMPUTE_EQUIV` 單飛狀態機並補齊非 core Step 5 `draining_exempt` 交接；拔除三件式跨進程 `.pin`/`.chain.lock` 借鎖重入；收斂 `rpc/channel.py` 交棒輪詢與佇列抽刪；完整保留 `PARALLEL`/`SERIALIZE`/`PREEMPT`、雙向 RPC、Idle TTL、`@periodic` 與 `@on_event(background_only=True)`（全倉 34 檔淨刪 2,613 行，累計淨刪 10,802 行）。 |
| **sub_04** | `sub_04_bootstrap_and_foundation_slimming` | Full Track | `Completed` | **第 4 刀（去重組裝與底座）**：移除 `factory.py` 死守衛 `_InternalKernelBuildGuard`、新增 `CliDispatcherPort` 收窄 `_LazyCliDispatcherProxy`（移除 22 個未用轉發與 12 個未用匯入）；移除 `foundation/{primitives,__init__}.py` 之 `IO_REPARSE_TAG_*`/`is_disallowed_reparse_tag`、拔除 `observability.py` Win32 `ctypes` `LockFileEx`/`.lock` 側車鎖與 `O_NOFOLLOW`、`profiler.py` `_TracemallocGuardState` 單例及 `sdk/client.py` 重複 Symlink/TOCTOU 樣板（保留 `is_allowed_posix_root_symlink`、`require_pure_*`、`DataclassCodec`/`SchemaExporter` 與 `proc.py`）；全 18 份活規格 1:1 通過 Gate 0、全 9 套件 `-B`/`-O -B` 雙模全綠並刷新 `core_v2/{handoff,ROADMAP}.md`（本輪淨刪 477 行，主計畫四刀累計 60 檔淨刪 **11,279 行**，生產碼由 93,121 降至 84,205 LOC）。 |

---

## 3. 主計畫里程碑與推進狀態 (Milestones)

- [x] **里程碑 1（`sub_01`）**：完成 `archive/core-v2-hardened` 歷史封存與第 1 刀（`yscb.py` + `module_slot.py` 拔除 CPython import 黑魔法），全套件通過。
- [x] **里程碑 2（`sub_02`）**：完成第 2 刀（`metadata` / `packaging` / `filesystem` / `system_module` 敵對微觀安全防線瘦身），全套件通過。
- [x] **里程碑 3（`sub_03`）**：完成第 3 刀（`execution` 併發與 Daemon 交棒狀態機精簡），全套件通過。
- [x] **里程碑 4（`sub_04`）**：完成第 4 刀（`factory.py` + `foundation` 精簡去重）、18 份 Active Living Specs 1:1 對齊與 `handoff.md` / `ROADMAP.md` 收斂結案。
