# 分類型主計畫總覽 (Umbrella Overview)

> 計畫名稱：Core 2.0 Dev 模組工具鏈增量演進計畫 (`2026_12_13_1140_core_v2_dev_toolchain_umbrella`)  
> 建立日期：2026-12-13  
> 計畫狀態：In Progress  
> Umbrella 模式：Incremental (增量演進型)  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 主計畫願景與目標 (Vision & Goals)

- **核心願景**：以增量演進方式設計並實作 Wave 1.3 **`dev 2.0`**（`core_v2/source/dev/`），同時作為首個運行於 `Core 2.0` 微內核之實戰模組，全面驗證 Core 2.0 SDK 門面、權限隔離、編譯原語與子行程機制的完備性，並閉環 `TODO-35` 與 `TODO-31`（跨平台確定性 Zip）。
- **架構邊界**：
  - 本體開發空間限定於 `core_v2/source/dev/`、`core_v2/source/core/`（僅在發現真實缺陷或最小公開編譯邊界需求時連動修補）、`core_v2/sub_module_design/` 與 `core_v2/tests/`；**1.x 主線 (`ys_codebase/source/**`) 零異動**。
  - 遵循 `AGENTS.md` §4 **`Honest-but-Buggy`** 基線（精簡可讀骨架優先，不引入過度防禦或敵對多租戶黑魔法）。
  - `dev` 自身為 Tier 0（100% Python 3.11+ 標準庫、零第三方依賴），並透過 [dev.md](../../core_v2/sub_module_design/dev/dev.md) 隨各 Stage 實戰回饋逐步收斂為正式 Active Living Spec。
- **漸進驗證與測試策略（增量免全量跑測）**：
  - 於 `dev test 2.0` 測試框架落地前，**暫停 Core 2.0 全量 9 套件回歸跑測**；改以「各階段專屬輕量測試檔（如 `core_v2/tests/test_dev_*.py`）+ 涉及 `core` 改動時加跑 `gate0` 守門」快速推進。
  - 待推進至 `dev test 2.0` 階段（預定 `sub_03`）後，再將既有臨時專門測試案例逐步移植至 `core_v2/source/dev/tests/` 並納入正式測試框架管理。

---

## 2. 子計畫拆分與執行矩陣 (Sub-Plan Breakdown)

> 本主計畫採 **Incremental（增量演進型）**，僅先鎖定 `sub_01` 範疇；其餘預定階段依前序實戰與 Dogfooding 回饋滾動調整並於啟動時正式開立目錄。

| 子計畫編號 | 子計畫目錄名稱 | 分流層級 | 當前狀態 | 核心範疇說明 |
| :---: | :--- | :---: | :---: | :--- |
| **sub_01** | `sub_01_core_bridge_and_dev_build_create` | Full Track | `Completed` | Core 編譯原語公開邊界（`SDK_ONLY` Task + `CoreConfig` 可覆寫 `AccessPolicy`）、`factory.py` `_schema.json` 格式修補（`TODO-35`）、`dev 2.0` 模組骨架、`dev build`（含 Tier 0/1 編譯與確定性 Zip `TODO-31`）與 `dev create` |
| **sub_02** | `sub_02_dev_check_v2` | Full Track | `Completed` | `dev check 2.0` 統一無特例通用靜態憲法檢查引擎（A~E 五大維度全 FAIL 基線、`config://dev` 宣告式 `rule_overrides` / `rule_severities` 覆寫、預設 `core.compile_contracts` 契約驗證與 `dev build` 前置預檢連動） |
| **sub_03** | `sub_03_dev_test_v2_workbench`（滾動預定） | Full Track | `Planned` | `dev test 2.0` 層級 1 測試工作台（`TestBench` / 共用沙盒 / 淘汰 `mark_passed()` 與 `hook.*.py`），並開始移植前期專門測試案例 |
| **sub_04** | `sub_04_dev_release_and_cleanroom_e2e`（滾動預定） | Full Track | `Planned` | `dev bump-*` / `release-check` / `release` / `release-git` / `index-patch` 發布治理，以及 `dev test 2.0` 層級 2 Clean-Room 部署 E2E 與 CI 宣告格式定案 |

---

## 3. 主計畫里程碑與推進狀態 (Milestones)

- [x] **里程碑 1（最小自舉閉環）**：Core 編譯原語與 `_schema.json` Bug 修補完成，`dev 2.0` 可執行 `dev create` 與 `dev build`（含自我打包並驗證 `core.install dev@build`）。
- [x] **里程碑 2（靜態守門閉環）**：`dev check 2.0` 落地並能直接檢查 `dev` 自身與下游模組，完成跨模組 import 與 `Honest-but-Buggy` 合規守門。
- [ ] **里程碑 3（測試框架與案例移植）**：`dev test 2.0` 層級 1 落地，前期臨時專門測試案例遷移至 `core_v2/source/dev/tests/`，解鎖 Wave 2 模組移植。
- [ ] **里程碑 4（發布治理與 E2E 閉環）**：完整發布流水線、`dev test 2.0` 層級 2 與 `core_v2/sub_module_design/dev/dev.md` 升格為正式 Active Living Spec。
