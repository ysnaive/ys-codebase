# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：R02 獨立覆核缺陷清零、漏實作規格補齊與全領域回歸測試加固 (sub_05)  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依據本機獨立逐檔覆核報告 [`R02_prefreeze_remediation_independent_audit_and_fix_handoff.md`](../R02_prefreeze_remediation_independent_audit_and_fix_handoff.md)，清零全部 `P0`、`P1` 與確定性 `P2` 缺陷、補齊 5 項漏實作規格、落盤永久自動化回歸測試，並透過無記憶規格書盲審收斂。
- **核心目標**：徹底修復 `sub_01`～`sub_04` 遺留缺陷與規格落差，真正打通 `TODO-34` 熱直通車（零冷內核建構），確保全 9 大驗證套件於標準與 `-O` 雙模 `100%` 通過且 `0 ResourceWarning`。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `core_v2` 六大功能域既有公開介面、`verify_execution_live.py` 測試框架與 18 份 Active Living Specs 守門體系。
- **邊界排除 (Explicitly Excluded)**：嚴禁修改 1.x `ys_codebase/source/*` 源碼；不破壞 `core.surface.sdk`（53 符號）與 `core.surface.sdk.advanced`（38 符號）公開門面契約。
- **架構影響範圍**：`core_v2/source/core/**`、`core_v2/yscb.py`、`core_v2/sub_module_design/**`、`core_v2/tests/**`、`core_v2/verify_execution_live.py` 及三層治理文檔。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 四項 `P0` 致命缺陷根因修復**：修正 `ModuleEnv` `close_all_lifo()`、將 `AtomicPackageDeployer._backup_existing_files` 移出目標目錄清理回滾區並保留 POSIX 執行位、`OfflinePackageEngine` 鎖定 `.config.local` 子目錄而非 `yscb_root`、以及禁止本機 Agent 會話透過 `CI=1` 偽造 `CI_PIPELINE` 繞過 `--approve`。
- **[P00:DR-02] 十一項 `P1` 安全與一致性加固及 `TODO-34` 真正打通**：打通 `_LazyCliKernelSession.try_fast_hot_invoke`（零 `WorkspaceKernel.__init__`、支援外部 `--workspace` 與 `profiler_tree` 合併），並完成 Win32 DACL Fail-Closed、`SignalWakeupGuard` `SIGTERM` 與執行緒回收、`redact_cli_args`、`sync_tree_from_manifest`、`surface_helpers`、`ContributesAggregator`/`services` 快取一致性、`engine` 獨立回滾與共享租約、`CONTROL_RESUME` `reloaded` 及跨進程 `ResourceWarning`/UTF-8 守門。
- **[P00:DR-03] 五項未落地規格補齊與全領域邊界加固**：落地單次 `--approve` 錯配即焚、長旗標保護、Worker `stdin` 引導密鑰（零命令列洩漏）、非持鎖 `on_init`/`on_shutdown` Hook 與跨模組匯入阻斷；以無全域快取之自標記不可變 `Mapping` 取代模組級 `@lru_cache`，並將全數修復鎖入 6 大領域與 E2E 永久回歸測試。

---

## 3. 開放議題與確認紀錄

- [x] 子計畫範圍、根因處方與回歸測試矩陣已確認（`Confirmed`）。
