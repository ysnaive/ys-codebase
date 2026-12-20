# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_01 `core.foundation.dag` 偏序原語、SDK 57 符號擴容與內核拓樸收斂
> 建立日期：2026-12-20
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade
> 狀態：Confirmed
> 模型：Unknown

> 計畫類型：Feature
> 模板版本：v1.2

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依據已拍板之 `R01_core_v2_wave2_upgrade_assessment.md`（`Concluded`）與 `core_v2/core_v2_wave2_addendum.md` §3（`REV-02`），啟動傘計畫首個子計畫 `sub_01`，並以 `/auto` 推進至 Phase 06 測試驗收守門。
- **核心目標**：
  1. 於 `Domain 1 (core.foundation)` 新增零 I/O、零鎖、零 `Any`、純標準庫偏序有向無環圖原語模組 `core/foundation/dag.py`。
  2. 同步匯出至 `core.foundation`（7 公開符號）與 `core.surface.sdk`（主 SDK 由 53 擴容至 57 符號，與 `sdk.advanced` 38 符號零交集）。
  3. 收斂內核 3 處手寫拓樸/環路邏輯（`aggregator.py`、`solver.py`、`registry.py`）至 `compile_dag`，並 1:1 原子同步活規格與 Gate 0 白名單。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `core.foundation.primitives`（`require_pure_bool`、`require_pure_str`、`require_typed_tuple`）；取代 `aggregator.py`、 `solver.py`、`registry.py` 三處重複拓樸與環路邏輯；保留 `mount.py` 單鏈能力折疊原實作避免過度抽象。
- **邊界排除 (Explicitly Excluded)**：
  - 不包含執行器（Runner/ThreadPool/Async）或任何 I/O 與鎖。
  - 不觸碰 `REV-01`（VFS `storage.local`）、`REV-03`（共用模組別名 CLI）或 1.x 主線檔案（`ys_codebase/source/**`、`docs/**`、`yscb.py`、`AGENTS.md`、`.agents/**`）。
  - `mount.py`（`_resolve_alias_chain`）維持現狀不強行收斂，不擴充 `core.filesystem.vfs` DAG 白名單。
- **架構影響範圍**：`core_v2/source/core/core/{foundation,surface/sdk,metadata/contributes,packaging/installer,filesystem/space}/`、`core_v2/source/core/tests/`、`core_v2/sub_module_design/{foundation,surface}/`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** `CompiledDag` 私有索引欄位（`_rank_by_id`、`_direct_deps`、`_direct_dependents`、`_ancestors_by_id`、`_descendants_by_id`）強制標記 `init=False, repr=False, compare=False`，統一經由模組級 `_mint_compiled_dag` 以 `MappingProxyType` 凍結寫入，並將 `_mint_compiled_dag` 登記至 `test_core_architecture.py` `_ALLOWED_FROZEN_INIT_FNS`，滿足 `verify_repo_meta.py` 禁私有 `__init__` 參數外洩與 Gate 0 凍結初始化守門。
- **[P00:DR-02]** `compile_dag` 建圖前對 `(dep -> node)` 平行有向邊去重再計 `in_degree`，防止重複 `after`/`before` 或 `registry.py` 同時出現於 `pos_compose`/`neg_compose` 導致誤判環路；`aggregator.py` 與 `solver.py` 呼叫端維持自引用過濾（`dep != self`）；`registry.py` 先解析目標以保留 `ErrorCode.SPACE_NOT_FOUND` 語意，再交由 `compile_dag` 檢環並轉譯 `DagCycleError` → `ErrorCode.SPACE_CYCLE`。
- **[P00:DR-03]** 同步更新 `test_core_architecture.py` DAG 白名單（新增 `core.foundation.dag` 並於 `core.filesystem.space` 放行 `core.foundation.dag`）、`test_surface_sdk.py` 53→57 符號契約，以及 `foundation.md`、`sdk.md`、`sdk_advanced.md` 活規格 1:1 對齊。

---

## 3. 開放議題與確認紀錄

- 2026-12-20：開發者已拍板確認 `R01` 評估結論與子計畫藍圖，授權啟動 `sub_01` 並執行 `/auto`。
