# 軟體工程 7 大知識維度與雙層文檔對齊規範 (`coding-docs`)

本指南掛載於 @{skill}("standards-docs")，定義軟體工程領域之「7 大抽象知識維度檢索地圖」與「中觀 `docs/` + 微觀 Docstrings 雙層文檔對齊」標準，適用於日常架構查閱、`code.p04` 衝擊盤點及 `code.p07` 結案審查。

---

## 1. 軟體工程 7 大抽象知識維度（知識檢索地圖）

知識庫按 `<Category>`（業務領域、模組或子系統路徑，如 `core` 或 `Render/Layout`）組織，各維度對應唯一真理載體：

| 維度 | 核心範疇 | 知識庫載體 (Carrier) | 查閱與更新守門條件 |
| :--- | :--- | :--- | :--- |
| **① 領域概念模型** | 領域通用語言、核心實體與名詞定義 | `docs/_project/ARCHITECTURE.md`<br>`docs/<Category>/README.md` | 理解全域與子系統實體概念；新增重大領域概念時更新 |
| **② 靜態邊界與拓撲** | 模組職責邊界（做與不做）、單向依賴方向 | `docs/_project/ARCHITECTURE.md`<br>`docs/<Category>/README.md` | 確認架構邊界與無環依賴；變更核心職責時同步更新 |
| **③ 中觀動態機制** | 跨實體協同、資料流、狀態機與通訊協議 | `docs/<Category>/[topic].md` | 理解複雜控制流、多階段管線與狀態轉移時查閱或獨立建檔 |
| **④ 公開介面 Docstrings** | 介面契約與承諾：前後置條件、型別簽名與例外 | 源碼公開介面 Docstrings / Headers | 修改公開介面簽名、傳參、回傳值或例外契約時隨源碼交付 |
| **⑤ `DESIGN_NOTES.md` 防坑** | 反直覺工程妥協、Workaround、效能／平台限制與不變量 | `docs/<Category>/DESIGN_NOTES.md` | 修改既有複雜模組前必讀；記錄 `DN-XX` + `[!CAUTION]` |
| **⑥ 人因操作與 `CLI_SPECIFICATION`** | 快速上手、組態矩陣、指令契約、範例與排錯 | `docs/<Category>/README.md`<br>`docs/_project/CLI_SPECIFICATION.md` | 查閱指令、組態與上手流程；變更 CLI 旗標或組態 Schema 時更新 |
| **⑦ 架構演進脈絡** | 重大重構背景、決策取捨與歷史追溯 | `@{path}("workflow.archived://")` 歸檔計畫<br>`docs/<Category>/DESIGN_NOTES.md` | 結案審查時確保架構變更已反映至現況文檔並可回溯至歸檔計畫 |

---

## 2. 軟體雙層文檔對齊規範 (Two-Tier Alignment)

軟體研發採用「中觀 `docs/` + 微觀 Docstrings」雙層對齊（**無全域根目錄變更日誌強制要求**，過程脈絡留存於 `@{path}("workflow.plans://")` 與 `@{path}("workflow.archived://")`）：

1. **中觀層（系統知識庫 `@{path}("workflow.docs://")`）**：
   - **架構與模組手冊**：`docs/_project/ARCHITECTURE.md`、`docs/_project/CLI_SPECIFICATION.md`、`docs/<Category>/README.md` 與獨立專題手冊 `docs/<Category>/[topic].md`。
   - **`DESIGN_NOTES.md` 防膨脹公理**：僅收錄反直覺設計取捨、不可見不變量與踩坑邊界（`DN-XX` + `[!CAUTION]`），嚴禁淪為一般功能介紹或修訂流水帳。
   - **嚴禁複製大段源碼實作**：實作細節以源碼為唯一真理，中觀文檔應以契約表格、狀態轉移矩陣或垂直 Mermaid 圖（`TD` / `sequenceDiagram`）表達，避免源碼修改後文檔瞬間過期。
2. **微觀層（Public API Docstrings 與 Why-Driven 註解）**：
   - **公開介面契約**：所有新增或異動之 Public API（類別、函式、DTO、CLI Task）必須具備精準 Docstring，說明職責、參數約束、回傳保證與顯式例外。
   - **Why-Driven 動機註解**：僅針對非顯而易見的不變量、競態防禦或相容妥協撰寫「為何如此」註解；**嚴禁在生產源碼或 Docstring 留存 `FR-XX`、`EC-XX`、`DR-XX`、`REV-XX`、`D1~D5`、`S1~S6` 等工單或審計編號**。

---

## 3. 與軟體研發工作流對接 (`code.p04` & `code.p07`)

- **動刀前盤點（`code.p04`）**：於實作計畫雙層文檔衝擊表預先標明須新增／修改／免更之 `docs/` 載體與 Public API Docstrings 目標。
- **結案驗收（`code.p07`）**：觸發 @{skill}("standards-docs") 逐項核對上述 7 大維度與雙層載體，確認零死鏈、零大段貼碼、零工單註解殘留，再勾選 `P07_walkthrough.md` 結案核對清單。
