# 測試計畫與驗證報告 (Test Plan & Verification)

> 功能名稱：Core 2.0 啟動器與模組載入器瘦身（第 1 刀：`yscb.py` + `module_slot.py`）  
> 建立日期：2026-12-12  
> 所屬主計畫：2026_12_12_1032_core_v2_skeleton_slimming_umbrella  
> 狀態：Passed  
> 模型：Gemini 4 Neon (High)  

> 模板版本：v1.4  

---

## 1. 自動化測試案例清單 (Automated Test Cases)

| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |
| :--- | :--- | :--- | :--- | :--- |
| **FT-01** | 靜態門禁 / AST | Gate 0 雙向 1:1 活規格簽名對齊、零 `Any`/`print`/`getattr`、單向 DAG、移除 `frozen_mod._gcd_import` 豁免與收斂 `_ALLOWED_KERNEL_REFLECTION_FUNCS`（`-B` 與 `-O -B` 雙模） | FR-03, FR-05, NFR-02 | `python -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/verify_execution_live.py --suite gate0` 及 `-O -B` 雙模 |
| **FT-02** | 靜態指標稽核 | `core_v2/yscb.py` LOC $\le 2,300$、`module_slot.py` 0 處 `sys._getframe`/`currentframe`、0 處全域 `builtins`/`importlib`/`_frozen_importlib`/`threading` monkey-patch；潔淨室（1.x `ys_codebase/source/**`、`docs/**`）零異動 | FR-01, FR-04, NFR-01 | PowerShell `Get-Content` / `Select-String` / `git diff --stat archive/core-v2-hardened -- core_v2/` |
| **FT-03** | 架構拔除回歸 | 6 大功能域自頂向下 15 階段實體拔除（`unplug`）無反向耦合 | FR-03, NFR-02 | `python -O -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/verify_execution_live.py --suite unplug` |
| **FT-04** | 整合與邊界測試 | `ProtectedModuleLoader` 零全域 hook 載入、同級 sibling 隔離、`yscb.<mod>.sdk` 跨模組直接依賴 DAG 門禁與循環阻斷、工作區隔離、反向依賴熱重載與 `@on_event(background_only=True)`（`-B` 與 `-O -B` 雙模） | FR-01, FR-02, FR-03, EC-01, EC-02, NFR-02 | `python -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/verify_execution_live.py --suite runtime_daemon` 及 `-O -B` 雙模 |
| **FT-05** | 契約與 SDK 測試 | `core.surface.sdk` 公開契約、模組槽位生命週期、控制面拔除後 SDK 行為一致性（`-B` 與 `-O -B` 雙模） | FR-01, FR-03, FR-05, NFR-02 | `python -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/verify_execution_live.py --suite surface_sdk` 及 `-O -B` 雙模 |
| **FT-06** | 端對端 E2E 測試 | `core_v2/yscb.py` `init` / `init --fix` / `self-update`、`--allow-bootstrap-mutation` 非互動守門、`pruned` 確定性還原與鏡像回退、Zip Slip / Zip Bomb / SHA-256 校驗、staging 原子部署與 CLI 委派全矩陣 | FR-04, FR-05, EC-03, EC-04, EC-05, NFR-02 | `python -B -W error::ResourceWarning -W error::SyntaxWarning core_v2/verify_execution_live.py --suite surface_cli_e2e` |

---

## 2. 測試執行紀錄表 (Test Execution Log)

| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 失敗根因 | 驗證時間 |
| :--- | :---: | :--- | :---: |
| **FT-01** | `Passed` | `gate0` `-B`（51.98s）與 `-O -B`（52.12s）雙模全綠，0 `ResourceWarning` / 0 `SyntaxWarning`，活規格 1:1 簽名與測試 AST 自審全過。 | 2026-12-12 |
| **FT-02** | `Passed` | `yscb.py`：5,081 $\to$ 2,233 LOC（-56.1%，達標 $\le 2,300$）；`module_slot.py`：3,679 $\to$ 2,352 LOC（-36.1%，Minor 偏差已記於 `P01-05_auto.md` §5.2）；`frames=0`、`monkey_patches=0`；全量淨減 5,166 行（`21 files changed, 1065 insertions(+), 6231 deletions(-)`）。 | 2026-12-12 |
| **FT-03** | `Passed` | `unplug`（`-O -B`）15 階段實體拔除全綠（28.03s，0 `ResourceWarning`）。 | 2026-12-12 |
| **FT-04** | `Passed` | `runtime_daemon` `-B`（87.45s）與 `-O -B`（81.94s）雙模全綠（0 `ResourceWarning`），完整覆蓋 `yscb.<mod>.sdk` DAG 門禁（真實 `import` 走 `_import_virtual_sdk`）、Tier 0/1 隔離與 `@on_event(background_only=True)`。 | 2026-12-12 |
| **FT-05** | `Passed` | `surface_sdk` `-B`（28.49s）與 `-O -B`（25.16s）雙模全綠（0 `ResourceWarning`）。 | 2026-12-12 |
| **FT-06** | `Passed` | `surface_cli_e2e` `-B`（1076.22s）全量端對端回歸全綠（0 `ResourceWarning`），涵蓋 `yscb.py` 雙原語、非互動守門、Zip Slip/SHA-256、鏡像回退、staging 原子部署與全 CLI 矩陣（註：staging->target 失敗回滾分支已由盲審靜態驗證）。 | 2026-12-12 |

---

## 3. 人工 / UX 驗證 Checkpoint (UX Verification Matrix)

> 驗證結果強制二元標定：`[測試通過]`（開發者實機驗收無誤）或 `[跳過/免測]`（開發者指示免測/暫緩）。嚴禁未測標記為已測！

| 驗證編號 | 驗證操作與預期效果 | 驗證結果標記 | 開發者確認紀錄 / 備註 |
| :--- | :--- | :---: | :--- |
| **UX-01** | 檢視 `sub_01` 瘦身結果（`core_v2/yscb.py` 5,081 $\to$ 2,233 LOC、`module_slot.py` 3,679 $\to$ 2,352 LOC 含 Minor 偏差說明、0 全域 hook / 0 堆疊幀守門、6 套件雙模全綠），確認是否准予進入 Phase 07 結案與提交 | `[跳過/免測]` | 開發者於 2026-12-12 明確指示免測並結案 commit |
