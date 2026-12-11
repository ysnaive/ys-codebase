# 分類型主計畫總覽 (Umbrella Overview)

> 計畫名稱：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 建立日期：2026-12-01  
> 計畫狀態：Completed  
> Umbrella 模式：Incremental (增量演進型)  
> 模型：Gemini 3.1 Pro  
> 模板版本：v1.2  

## 1. 主計畫願景與目標 (Vision & Goals)

- **核心願景**：
  - 於 Core 2.0 正式封版與切換前，根治九維度深度審計（`R01`）、本地端獨立逐檔覆核（`R02`）與下游三大代表模組對接 DX 推演（`R03`）揭露之全部 `P0`、`P1` 與確定性 `P2` 缺陷、完成 5 項漏實作規格與 5 組下游對接正交窄門解鎖、落盤全領域永久自動化回歸測試，並透過多輪無記憶規格書盲審子代理收斂至 `P0 = 0, P1 = 0`。
- **架構邊界**：
  - 涵蓋 `ys_codebase/config/core/contribute.json`、`.gitignore`、`core_v2/source/core/**`（六大領域 94 支 `.py`）、`core_v2/yscb.py`、18 份 Active Living Specs + `dev.md`、`core_v2/tests/**`、`core_v2/verify_execution_live.py` 及三層治理文檔（`core_v2/handoff.md`、`core_v2/ROADMAP.md`、`plans/roadmap/TODO.md`、`CHANGELOG.md`）。

## 2. 子計畫拆分與執行矩陣 (Sub-Plan Breakdown)

| 子計畫編號 | 子計畫目錄名稱 | 分流層級 | 當前狀態 | 核心範疇說明 |
| :---: | :--- | :---: | :---: | :--- |
| **sub_01** | `sub_01_sync_guardrails_and_test_gates` | Standard Track | `Completed` | 手術 `S6`：修正 `contribute.json` URI 根錨定排除規則救回 `packaging/env/`、強化 `test_gate0.py` 與 `test_unplug.py` 15 階段基礎守門 |
| **sub_02** | `sub_02_tx_rollback_and_trust_boundaries` | Standard Track | `Completed` | 手術 `S1` + `S2`：實作 `sync_tree_from_manifest` 與 `ensure_private_dir` 初版、跨倉 `SecurityTier.GATED` 阻斷、UNC 與 NAT64/CGNAT SSRF 防護 |
| **sub_03** | `sub_03_signal_thread_subprocess_lifecycle` | Standard Track | `Completed` | 手術 `S5`：無鎖訊號佇列初版、`_YSCB_TREE_ID` 繼承、`transient_aborted` 保護與 `skip_module_init=True` 降級載入韌性 |
| **sub_04** | `sub_04_hot_path_perf_and_ssot_convergence` | Standard Track | `Completed` | 手術 `S3` + `S4`：`UriMountTable` 前綴快篩、線性 DP Glob 核心、熱服務與貢獻聚合快取初版 |
| **sub_05** | `sub_05_r02_audit_remediation_and_test_hardening` | Standard Track | `Completed` | 根治 `R02` 全部 4 項 `P0`、11 項 `P1`、確定性 `P2` 與活規格衝突，真正打通 `TODO-34` 熱直通車、補齊 5 項未落地規格並寫入全 6 套領域／E2E 永久回歸測試 |
| **sub_06** | `sub_06_downstream_dx_unlock_and_spec_parity` | Standard Track | `Completed` | 解鎖下游對接 5 大正交窄門（`ScopedVfs.*_through_readonly`、`import_tree_dereferencing_symlinks`、`core.schema.inspect`、`core.env.list` 現役標記、`SpaceClient.reset_cursor`、`has_foreground_waiters` 與生命週期事件）並 1:1 對齊 Living Specs |

## 3. 主計畫里程碑與推進狀態 (Milestones)

- [x] **里程碑 0 (`R01`～`R03`)**：完成預封版深度審計（[`R01`](./R01_core_v2_prefreeze_deep_audit_report.md)）、本地獨立覆核交接（[`R02`](./R02_prefreeze_remediation_independent_audit_and_fix_handoff.md)）與下游三模組 DX 對接推演（[`R03`](./R03_downstream_dx_evaluation_and_unlock_handoff.md)）。
- [x] **里程碑 1 (`sub_01`～`sub_04`)**：完成首輪六大架構手術基線並修正計畫紀錄對齊實際產物。
- [x] **里程碑 2 (`sub_05`)**：完成 [`sub_05_r02_audit_remediation_and_test_hardening`](./sub_05_r02_audit_remediation_and_test_hardening/P00_discuss.md) 全量缺陷清零、5 項規格補齊與永久回歸測試落盤。
- [x] **里程碑 3 (`sub_06`)**：完成 [`sub_06_downstream_dx_unlock_and_spec_parity`](./sub_06_downstream_dx_unlock_and_spec_parity/P00_discuss.md) 下游 DX 解鎖、18 份活規格對齊與多輪無記憶規格書盲審收斂（`P0 = 0, P1 = 0`）。
