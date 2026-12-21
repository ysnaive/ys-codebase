---
name: documentation
description: 撰寫與審校專案系統知識庫文檔（docs/ 之 ARCHITECTURE、README、專題手冊與 DESIGN_NOTES）與公開介面 Docstring。觸發情境：查閱或更新 docs/ 文檔、補充公開介面註解，或執行結案雙層文檔對齊審查前。
---

# 專案知識庫架構與閱讀導引 (Documentation)

本技能定義「系統知識庫（`@{path}("workflow.docs://")`）」與「開發過程紀錄（`@{path}("workflow.plans://")`）」的職責邊界、軟體工程 7 大抽象知識維度檢索地圖，以及查閱／撰寫知識庫文檔之標準作業程序。

---

## 1. 核心定位：過程紀錄與現況 SSOT 分離

專案嚴格區分「過程導向的計畫紀錄」與「狀態導向的系統知識庫」，切勿混用：

| 系統 | 語意定位 | 職責與生命週期 | 內容性質 |
| :--- | :--- | :--- | :--- |
| **開發過程紀錄** | `@{path}("workflow.plans://")` / `@{path}("workflow.archived://")` | 記錄探索、決策與任務推進；**結案歸檔後永久凍結唯讀** | 過程導向、`DR` 決策脈絡與 `changelog.md` 帳本（由 `@{skill}("workflow-sop")` 管轄） |
| **系統知識庫** | `@{path}("workflow.docs://")` | 記錄現況事實、架構拓撲與防坑邊界；**隨代碼持續演進** | 狀態導向、唯一現況真理（SSOT）、邊界契約（由本技能管轄） |

> [!IMPORTANT]
> **知識庫只陳述客觀現狀與防坑邊界，不記錄開發過程爭辯或修訂流水帳。** 歷史脈絡保留於已歸檔之 `@{path}("workflow.archived://")` 計畫目錄。

---

## 2. 軟體工程 7 大抽象知識維度（知識檢索地圖）

知識庫按 `<Category>`（業務領域、子系統或多層命名空間，如 `core` 或 `Render/Layout`）組織：

| 維度 | 核心範疇 | 知識庫載體 (Carrier) | 查閱與更新守門條件 |
| :--- | :--- | :--- | :--- |
| **① 領域概念模型** | 領域通用語言、核心實體與名詞定義 | `docs/_project/ARCHITECTURE.md`<br>`docs/<Category>/README.md` | 理解全域與子系統實體概念；新增重大領域概念時更新 |
| **② 靜態邊界與拓撲** | 模組職責邊界（做與不做）、依賴方向 | `docs/_project/ARCHITECTURE.md`<br>`docs/<Category>/README.md` | 確認架構邊界與依賴方向；變更核心職責時同步更新 |
| **③ 中觀動態機制** | 跨實體協同、資料流、狀態機與協議 | `docs/<Category>/[topic].md` | 理解複雜控制流、管線與狀態轉移時查閱或獨立建檔 |
| **④ 介面契約與承諾** | 前後置條件、錯誤型態、I/O Schema | 源碼公開介面 Docstrings / Headers | 修改公開介面簽名、傳參、回傳值或例外時隨源碼交付 |
| **⑤ 工程妥協與防坑** | 反直覺設計、效能/平台限制與不變量 | `docs/<Category>/DESIGN_NOTES.md` | 修改既有複雜模組前必讀；記錄 `DN-XX` + `[!CAUTION]` |
| **⑥ 人因操作引導** | 快速上手、組態矩陣、範例與故障排查 | `docs/<Category>/README.md`<br>`docs/_project/CLI_SPECIFICATION.md` | 查閱指令、組態與上手流程；變更 CLI 或組態時更新 |
| **⑦ 架構演進脈絡** | 重大重構背景、決策取捨與歷史追溯 | `@{path}("workflow.archived://")` 歸檔計畫<br>`docs/<Category>/DESIGN_NOTES.md` | 結案審查時確保架構變更已反映至現況文檔並可回溯至歸檔計畫 |

---

## 3. 查閱與撰寫分流 SOP（按需載入作者指南）

- **情境 A：僅需「閱讀／檢索」既有知識庫**：
  1. 先查 `docs/_project/ARCHITECTURE.md` 或目標子系統之 `<Category>/README.md` 定位組件。
  2. 修改任何既有複雜模組前，**優先檢查該分類下是否存在 `DESIGN_NOTES.md`**，避免誤改已知不變量或踩入防坑邊界。
- **情境 B：需要「撰寫／新增／修改」知識庫文檔，或執行結案雙層文檔審查**：
  - **[!] 強制按需載入**：動筆前**必須先讀取 [author_guide_and_checklist.md](./references/author_guide_and_checklist.md)**，遵循 Q1–Q5 歸屬決策樹、中觀專題手冊 5 大情境、雙層交付模型、超連結與圖表規範、YAML Frontmatter Schema 與 5 項自檢清單。

---

## 4. 領域文檔規範擴充

@{slot}("DOCUMENTATION_DOMAIN_GUIDES")

---

## 常見踩坑指南 (Gotchas)

- **嚴禁把「開發過程修訂流水帳」寫進 `@{path}("workflow.docs://")` 主文檔**：知識庫只描述「系統現況（Status-Oriented）」，勿在 `README.md` 堆砌「某月把 v1 改成 v2」之過程紀錄（歷史追溯以歸檔計畫目錄為準）。
- **嚴禁在知識庫複製貼上大段源碼實作**：實作細節以源碼為唯一真理，文檔應以表格、契約摘要或垂直 Mermaid 圖呈現，避免源碼變動後文檔立刻過期。
- **嚴禁在修改複雜模組前漏讀 `DESIGN_NOTES.md`**：反直覺防坑設計與不變量多集中於此，動手前先查閱可避免重蹈歷史覆轍。
