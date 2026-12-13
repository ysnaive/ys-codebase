# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 敵對微觀安全防線瘦身（第 2 刀：`metadata` / `packaging` / `filesystem` / `system_module`）  
> 建立日期：2026-12-12  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Confirmed  
> 模型：Gemini 4 Neon (High)  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依主計畫 `umbrella_overview.md` 第 2 刀規劃（接續 `sub_01` 結案 `703d22d6`），依 `AGENTS.md` §4 `Honest-but-Buggy` 開發基底準則，瘦身 `metadata/{config,contributes}`、`packaging/installer/{provider,update_checker}`、`filesystem/{fs,vfs}` 與 `surface/bootstrap/system_module.py` 中屬於敵對多租戶等級與不可維護底層黑魔法之微觀安全防禦，並同步清理對應活規格與過度防禦測試。
- **核心目標**：
  1. **消除知識盲區與底層黑魔法**：拔除 911 行正則 ReDoS 代數分析器、600 行 NAT64/IP-tier SSRF Pinned Socket 堆疊、Win32 `ctypes` `advapi32` DACL 操弄、詞法 UNC 同源檢核、逐段 symlink TOCTOU / 重型 `O_NOFOLLOW` 檢核、孤立 UTF-16 Surrogate 專門洗滌、四維配額雙遍指紋 tree import 與同倉業務模組過度實體路徑遮蔽。
  2. **100% 保留 `Honest-but-Buggy` 業務與安全骨架**：保留 JSON Schema 驗證與 `secret_field` `[REDACTED]` 脫敏、基本 `http`/`https`（非 loopback 強制 HTTPS）+ 重導向上限 + 大小上限、`.config.local` POSIX `0o700`/`0o600` 隔離、跨工作區隔離（`is_active_cross_workspace_call()`）、`storage.local://` / `config.local://` / `/readonly` 基本隔離、路徑防穿越（`..` / 基本 `is_symlink()`）、原子寫入（`.tmp -> os.replace`）與 `ScopedVfs.import_tree_dereferencing_symlinks` 下游功能契約。
- **既有組件復用與查重 (Reuse Discovery)**：
  - `packaging/installer/provider.py` 之標準 `urllib.request` Opener 與輕量 `_SafeHttpRedirectHandler` 可直接對齊 `sub_01` 已實證之 `core_v2/yscb.py` 簡潔範式（驗 `http`/`https` + 非 loopback 強制 HTTPS + 重導向上限 + 大小上限）。
  - `filesystem/fs/atomic.py` 之 `ensure_private_dir` 保留既有公開簽名（供 `vfs/provider.py`、`config/matrix.py`、`installer/engine.py` 復用），內部由 Win32 `ctypes` DACL 改為單純跨平台建目錄 + POSIX `os.chmod(..., 0o700)`。
- **邊界排除 (Explicitly Excluded)**：
  - 不觸及 `sub_03`（`execution/{runtime,daemon,rpc}` 併發與交棒狀態機）與 `sub_04`（`surface/bootstrap/factory.py`、`foundation/{primitives,codec,profiler}.py` 之 `require_pure_*` 與 `MemoryTrackingGuard`；唯若移除 `is_disallowed_reparse_tag` 跨及 `foundation/primitives.py` 則明確納管或留待 `sub_04`）。
  - 不觸及 1.x 主線（`ys_codebase/source/**`、`docs/**`、`.vscode/settings.json`）與 `core.surface.sdk`（53 符號）/ `sdk.advanced`（38 符號）既有公開契約。
  - 保留 `core.env.list` `site_packages_uris` 與 `@on_event(..., background_only=True)`。
- **架構影響範圍**：
  - `core_v2/source/core/core/metadata/{config/matrix.py, config/__init__.py, contributes/validator.py, contributes/surface_helpers.py}`
  - `core_v2/source/core/core/packaging/installer/{provider.py, update_checker.py}`
  - `core_v2/source/core/core/filesystem/{fs/atomic.py, vfs/provider.py, vfs/scoped.py}`
  - `core_v2/source/core/core/surface/bootstrap/system_module.py`
  - 對應活規格（`metadata/config.md`、`packaging/installer.md`、`filesystem/{fs,vfs}.md`、`surface/composition_and_bootstrap.md`）與測試集（`test_metadata_packaging.py`、`test_filesystem.py`、`test_surface_cli_e2e.py`、`test_gate0.py`）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `metadata/config/matrix.py` 拔除 911 行 ReDoS 代數分析器與詞法 UNC 同源檢核**：
  - 移除 `matrix.py:L578-1488`（`_RxUnicodeCategories`、`_RxUnicodeCaseIndex`、`_RxAnalyzer`、`has_regex_redos_risk`）與 `metadata/config/__init__.py` 匯出、移除 `contributes/validator.py` 呼叫點；Schema `pattern` 維持基本 `re.compile()` 語法驗證與長度上限。
  - 移除 `matrix.py` `_cfg_check_lexical_host_path_unc`、`contributes/surface_helpers.py` `_is_safe_lexical_local_or_same_share` 與 `packaging/installer/provider.py` `ins_assert_lexical_unc_same_share`（及其 `update_checker.py` 呼叫點），回歸標準路徑解析與基本 `HostPath` 邊界校驗。
- **[P00:DR-02] `packaging/installer/provider.py` 拔除 600 行 NAT64/IP-tier SSRF Pinned Socket 堆疊**：
  - 移除 `_SsrfSpecialNetworks`、`_classify_ip_tier`、`_ProviderHttpTierBudget`、`_PinnedProviderHttpConnection` / `_PinnedProviderHttpsConnection` / `_PinnedProviderHttpHandler` / `_PinnedProviderHttpsHandler` 與重型 149 行 `_SafeHttpRedirectHandler`；改為與 `core_v2/yscb.py` 一致之精簡標準 `urllib.request` Opener（驗 `http`/`https`、非 loopback 拒明文 HTTP、重導向上限、串流大小上限，並確保重導向異常前關閉 `fp`）。
- **[P00:DR-03] `filesystem/fs/atomic.py` 與 `vfs/provider.py` 拔除 Win32 `ctypes` DACL、逐段 TOCTOU 與孤立 Surrogate 專用洗滌**：
  - 移除 `atomic.py` `_WinSidAndAttributes`、`_extract_sid_pointer_from_token_user`、`_windows_owner_only_sd`、`_open_windows_owner_only_temp_fd`、`_tighten_windows_private_path_dacl` / `_tighten_windows_private_dir_dacl`（~150 LOC Win32 `ctypes` 黑魔法），`ensure_private_dir` 與 `atomic_write_bytes(mode=0o600)` 改以標準 `mkdir` + POSIX `os.chmod` 實作（保留函數簽名零破壞）。
  - 將 `is_contained_nonsymlink_path` / `_walk_nonsymlink_path` / `_open_verified_nofollow_regular` 收斂為簡潔 Containment（`Path.resolve().is_relative_to(...)`）+ 基本 `is_symlink()` 檢查；移除 `atomic.py` 與 `vfs/scoped.py` 局部 `_has_lone_surrogate` 輔助（`HostPath` / `require_pure_str` 仍留待 `sub_04` 評估）；`is_symlink_or_reparse` 收斂為基本 `os.path.islink()`（`foundation/primitives.py:is_disallowed_reparse_tag` 留待 `sub_04` 統一處理，不跨刀動 `foundation/`）。
- **[P00:DR-04] `filesystem/vfs/scoped.py` 精簡 `import_tree_dereferencing_symlinks`（297 $\to$ ~65 LOC）**：
  - 完整保留公開方法簽名與功能語意（將來源目錄解參照符號連結匯入目標 VFS 空間），移除四維靜態配額（深度/項目/單檔/總量上限）與無 RAM 雙階段 SHA-256 指紋防 TOCTOU 二次走訪，保留循環連結偵測（`visited (st_dev, st_ino)`）、來源目錄邊界防逃逸與原子寫入。
- **[P00:DR-05] `surface/bootstrap/system_module.py` 收斂同倉實體路徑遮蔽，嚴格保留跨倉隔離**：
  - 保留所有 `is_active_cross_workspace_call()` 跨倉隔離與敏感組態 `[REDACTED]` 脫敏。
  - 對**同工作區**受信任業務模組呼叫（`not cross_ws`），放開 `core.status`（`host_dir`/`yscb_root`）、`core.env.list`（`env_dir`/`site_packages_dirs`，並**同時保留** `site_packages_uris`）、`core.vfs.*` 與 `core.file_lock.*` 之實體路徑可見性與錯誤訊息原樣回傳（不再因 `caller_mod != CORE_MODULE_ID` 而人為遮蔽同倉路徑）。

---

## 3. 開放議題與確認紀錄

- **[已確認 — 2026-12-12]**：
  1. **DR-01 ~ DR-05 切刀範圍**：開發者確認全部照案執行。
  2. **Reparse Tag 歸屬（DR-03）**：確認將 `foundation/primitives.py:is_disallowed_reparse_tag` 留待 `sub_04` 統一清理並已補記至 `umbrella_overview.md` `sub_04` 範疇，`sub_02` 嚴格不跨動 `foundation/`。
  3. **同倉實體路徑可見性（DR-05）**：確認採納 DR-05——同倉業務模組放開 `core.status` / `core.env.list`（保留 `site_packages_uris`）/ `core.vfs.*` / `core.file_lock.*` 實體路徑，跨倉（巢狀 `ws_A -> ws_B`）嚴格維持既有隔離與遮蔽。
