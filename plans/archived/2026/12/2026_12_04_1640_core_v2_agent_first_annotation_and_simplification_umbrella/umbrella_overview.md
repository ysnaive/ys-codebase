# 分類型主計畫總覽 (Umbrella Overview)

> 計畫名稱：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 建立日期：2026-12-04  
> 計畫狀態：Completed  
> Umbrella 模式：Pre-planned (預先規劃型)  
> 模型：Unknown  
> 模板版本：v1.2  

## 1. 主計畫願景與目標 (Vision & Goals)

- **核心願景**：
  - 針對 Core 2.0 內核（`core_v2/source/core/core/**` 共 94 檔與啟動器 `core_v2/yscb.py`，合計 **95 個 Python 檔案 / 最終 88,632 LOC / 4,075 個契約標註符號**）依 `Gate 0` 嚴格拓樸正序（Wave 1 `foundation` 至 Wave 6 `surface` + `yscb.py`）完成：① Agent-First 四層繁體中文無歧義意圖標註 100% 覆蓋（經 AST `strip_docstrings` 驗證 Step 1 零執行語意漂移且 `Gate 0` 噪音正則 0 命中）；② 全數確定性內部冗餘防禦與重複樣板收斂；③ 依開發者授權保留非確定性公開門面不變，並將跨波次《契約級調整候選清單》結構化建檔供後續統一拍板。
- **架構邊界**：
  - 涵蓋 `core_v2/source/core/core/**`、`core_v2/yscb.py`、`core_v2/sub_module_design/**`（僅 Wave 1 經開發者明確拍板同步更新 `FND-C02`，Wave 2～Wave 6 100% 保留公開門面）與 `core_v2/tests/**`；零修改 1.x `ys_codebase/source/*` 源碼。

## 2. 子計畫拆分與執行矩陣 (Sub-Plan Breakdown)

| 子計畫編號 | 子計畫目錄名稱 | 分流層級 | 當前狀態 | 核心範疇說明 |
| :---: | :--- | :---: | :---: | :--- |
| **sub_01** | `sub_01_foundation_intent_and_simplification` | Standard Track | `Completed` | Wave 1 (L0 `foundation` 7 檔)：四層繁中標註、`FND-C02` 公開整併與內部重複防禦精簡（保留 `FND-C01` 待決） |
| **sub_02** | `sub_02_filesystem_intent_and_simplification` | Standard Track | `Completed` | Wave 2 (L1 `filesystem` 21 檔)：跨平台鎖與 Symlink 防護意圖標註及內部收斂（保留公開門面 `FS-C01`～`FS-C05`） |
| **sub_03** | `sub_03_metadata_intent_and_simplification` | Standard Track | `Completed` | Wave 3 (L2 `metadata` 14 檔)：`config` 與 `contributes` 四層繁中標註及 `META-01`～`META-22` 內部收斂（保留 `META-C01`～`META-C04`） |
| **sub_04** | `sub_04_packaging_intent_and_simplification` | Standard Track | `Completed` | Wave 4 (L3 `packaging` 14 檔)：`env` 共享池與 `installer` 交易機四層繁中標註及 `PKG-01`～`PKG-06` 內部收斂（保留 `PKG-C01`～`PKG-C04`） |
| **sub_05** | `sub_05_execution_intent_and_simplification` | Standard Track | `Completed` | Wave 5 (L4 `execution` 22 檔)：五大執行引擎子域四層繁中標註及 `EXE-01`～`EXE-06` 內部收斂（保留 `EXE-C01`～`EXE-C05`） |
| **sub_06** | `sub_06_surface_intent_and_simplification` | Standard Track | `Completed` | Wave 6 (L5 `surface` 15 檔 + `yscb.py` + `core/__init__.py`)：對外入口與組裝根四層繁中標註及 `SRF-01`～`SRF-08` 內部收斂（保留 `SRF-C01`～`SRF-C05`） |

## 3. 主計畫里程碑與推進狀態 (Milestones)

- [x] **里程碑 1 (`sub_01` — Wave 1 `foundation`)**：完成 L0 原語底座 7 檔 Step 1 全量繁中無歧義標註、Step 2 拍板與 Step 3 精簡遷移。
- [x] **里程碑 2 (`sub_02` — Wave 2 `filesystem`)**：完成 L1 檔案與沙盒層 21 檔全量繁中標註與保留門面之內部防禦精簡。
- [x] **里程碑 3 (`sub_03` — Wave 3 `metadata`)**：完成 L2 組態矩陣與貢獻點層 14 檔全量繁中標註與 `META-01`～`META-22` 驗證樣板收斂。
- [x] **里程碑 4 (`sub_04` — Wave 4 `packaging`)**：完成 L3 環境池與安裝器層 14 檔全量繁中標註與 `PKG-01`～`PKG-06` 內部收斂。
- [x] **里程碑 5 (`sub_05` — Wave 5 `execution`)**：完成 L4 執行期與 RPC 內核層 22 檔全量繁中標註與 `EXE-01`～`EXE-06` 內部收斂。
- [x] **里程碑 6 (`sub_06` — Wave 6 `surface` + `yscb.py`)**：完成 L5 門面與啟動組裝層 16 檔（及根 `core/__init__.py`）全量繁中標註、`SRF-01`～`SRF-08` 內部收斂與雙模 9 大套件全倉結案驗收。
