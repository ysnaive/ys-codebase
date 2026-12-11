# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：雲端同步組態與靜態/實機驗證守門純化 (sub_01)  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Completed  
> 模型：Gemini 3.1 Pro  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 根倉 `contribute.json` URI 根錨定與 2.0 Schema 純化 | 將未錨定 `build`/`dist`/`target`/`env` 改為 `project://` 根錨定，補齊 `.config.local` 排除並移除 1.x `large_file_threshold_mb` 與 `follow_symlinks`，救回 `core/packaging/env/` 5 檔。 | P0 | [P00:DR-01] |
| **FR-02** | `verify_execution_live.py` 與 `_harness.py` 真實零洩漏守門 | 掛載 `sys.unraisablehook` 攔截器、每階段雙輪 `gc.collect()`、子進程注入 `PYTHONWARNINGS=error::ResourceWarning`，並補齊 macOS `lsof` 與 Windows `Win32_Process` 孤兒進程偵測（`TODO-30`）。 | P0 | [P00:DR-01] |
| **FR-03** | `test_gate0.py` 與 `test_unplug.py` 盲區封堵 | 展開 `node.level > 0` 相對匯入與 `ast.Import` 納入 `__all__` 守門、禁止非 Enum/Dataclass 類別可變容器屬性、拒絕空白 Spec Stub，並擴充 `test_unplug.py` 至 15 階段子層拔除探針。 | P0 | [P00:DR-01] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 非 URI 排除規則前導斜線被 `strip('/')` 剝除 | 採用 `project://env` 等語意 URI 座標使 1.x 與 2.0 同時精確錨定專案根目錄。 |
| **EC-02** | `sys.UnraisableHookArgs` 於執行期 `get_type_hints` 不存在 | 定義具名 `_UnraisableArgsProto(Protocol)` 滿足執行期型別反射。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 雙代相容性 | `ys_codebase/config/core/contribute.json` 同時通過 1.x `contributes check` (28/28) 與 2.0 `CoreSpaceContribution` 嚴格校驗。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!CAUTION]` Gate 0 靜態 AST 紀律**：核心與測試 `.py` 檔案嚴禁出現追蹤編號字面量、`Any`、`getattr`、函式內局部 `import`、裸 `assert` 與未對齊 Living Spec 之簽名變更。

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

嚴格遵循六大領域單向 Poset DAG（`foundation` -> `filesystem` -> `metadata` -> `packaging` -> `execution` -> `surface`），所有共用原語下沉至允許依賴之底層領域並同步更新對應 Living Spec。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `ys_codebase/config/core/contribute.json`, `.gitignore`, `core_v2/source/core/.yscbignore`, `core_v2/verify_execution_live.py`, `core_v2/tests/_harness.py`, `core_v2/tests/test_gate0.py`, `core_v2/tests/test_unplug.py` | Modify | 落實本子計畫架構手術與邊界防禦修補 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01] 1:1 Living Spec 同步**：任何跨子套件公開輔助原語或生命週期協定擴充，均同輪更新 `core_v2/sub_module_design/` 並通過 `test_gate0.py` 雙向對位驗證。

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

維持 `core.surface.sdk`（53 符號）與 `core.surface.sdk.advanced`（38 符號）公開匯出集合 100% 不變；內部跨子套件原語透過各自領域 `__init__.__all__` 正規匯出。

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：所有功能需求均對齊根因手術處方
- [x] **邊界防護**：所有異常路徑具備確定性結構化錯誤碼或安全回退
- [x] **依賴純淨**：100% 通過 `test_gate0.py` 與 15 階段 `test_unplug.py`

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **子模組規格** | `core_v2/sub_module_design/**` | Modify | 維持實作與 Living Specs 1:1 對齊 |
| **交接與路線圖** | `core_v2/handoff.md`, `core_v2/ROADMAP.md`, `plans/roadmap/TODO.md` | Modify | 結案時同步更新完成狀態與技術債清償紀錄 |

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：完成核心源碼根因手術與 Living Spec 對齊
- [x] **TASK-02**：完成專項單元/整合回歸測試並通過 `verify_execution_live.py` 實機守門

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
