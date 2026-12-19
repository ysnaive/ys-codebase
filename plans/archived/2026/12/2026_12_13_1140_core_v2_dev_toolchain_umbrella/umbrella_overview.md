# 分類型主計畫總覽 (Umbrella Overview)

> 計畫名稱：Core 2.0 Dev 模組工具鏈增量演進計畫 (`2026_12_13_1140_core_v2_dev_toolchain_umbrella`)  
> 建立日期：2026-12-13  
> 計畫狀態：Completed  
> Umbrella 模式：Incremental (增量演進型)  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 主計畫願景與目標 (Vision & Goals)

- **核心願景**：以增量演進方式設計並實作 Wave 1.3 **`dev 2.0`**（`core_v2/source/dev/`），同時作為首個運行於 `Core 2.0` 微內核之實戰模組，全面驗證 Core 2.0 SDK 門面、權限隔離、編譯原語與子行程機制的完備性，並閉環 `TODO-35` 與 `TODO-31`（跨平台確定性 Zip）。
- **架構邊界**：
  - 本體開發空間限定於 `core_v2/source/dev/`、`core_v2/source/core/`（僅在發現真實缺陷或最小公開編譯邊界需求時連動修補）、`core_v2/sub_module_design/` 與 `core_v2/source/core/tests/`（`core_v2/tests/` 已於 `sub_05` 除役）；**1.x 主線 (`ys_codebase/source/**`) 零異動**。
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
| **sub_03** | `sub_03_dev_test_v2_engine_and_fixtures` | Full Track | `Completed` | `dev test 2.0` 核心引擎與 `dev.testing` TestFixture 工具集（YsLib 三軸正交宣告、三層基類、二層沙盒、Auto-Contract 2.0、兩段平行/串行 Worker、Core 公開 `YSCB_TEST_SANDBOX` 最小橋接；排除既有測試移植，以 `dev check/build` 驗證） |
| **sub_04** | `sub_04_dev_self_tests_onboarding` | Full Track | `Completed` | `dev` 公開 SDK Surface (`sdk.py` / `yscb.dev.sdk`)、`dev check` 檔案放置／測試基類規則補齊（預設統一 FAIL）、`dev` 自身測試全面上行至 `core_v2/source/dev/tests/`（移植並除役 `test_dev_build_create` / `test_dev_check`）與方案 B Core VFS 效能收斂（`dev test dev` DAILY `39/39`、`--all-scopes` `43/43` 全綠） |
| **sub_05** | `sub_05_core_tests_migration_and_retire` | Full Track | `Completed` | 修復並核銷 `TODO-38` `LogRotator` Windows 競態、`sandbox_provisioner` 依賴略過 `tests/`、`core` 既有測試全面拆細為 `test_*` 遷入 `core_v2/source/core/tests/`（日常 62 支／全量 117 支）、抽出極簡 `core_v2/verify_repo_meta.py`（1,411 行）並正式除役 `core_v2/tests/` 與 `verify_execution_live.py` |
| **sub_06** | `sub_06_dev_release_and_active_spec` | Full Track | `Completed` | Core R1-b / `yscb://` 非保留子目錄與移出 `module.release://`、`dev` 宣告式 `.changes/` 變更集、`dev/readonly` + `dev manifest`、`dev release-check / release / index-patch`（零下游假設 + `DEV_MODULE_RELEASED_EVENT`）、`dev.md` 升格 Active Living Spec 與實機 `core_v2/yscb.py` Dogfooding 驗證 |

---

## 3. 主計畫里程碑與推進狀態 (Milestones)

- [x] **里程碑 1（最小自舉閉環）**：Core 編譯原語與 `_schema.json` Bug 修補完成，`dev 2.0` 可執行 `dev create` 與 `dev build`（含自我打包並驗證 `core.install dev@build`）。
- [x] **里程碑 2（靜態守門閉環）**：`dev check 2.0` 落地並能直接檢查 `dev` 自身與下游模組，完成跨模組 import 與 `Honest-but-Buggy` 合規守門。
- [x] **里程碑 3（測試工具集與自舉上行）**：`dev test 2.0` 與 `dev.testing` 落地（`sub_03`），`dev` 自身測試全面上行自舉全綠（`sub_04`）。
- [x] **里程碑 4（Core 測試移植與過渡除役）**：`core` 測試移植至 `core_v2/source/core/tests/` 並正式除役 `core_v2/tests/` 與 `verify_execution_live.py`（`sub_05`）。
- [x] **里程碑 5（發布治理與 Active Spec）**：完整發布流水線落地，`core_v2/sub_module_design/dev/dev.md` 升格為正式 Active Living Spec（`sub_06`）。
