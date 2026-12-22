---
name: standards-docs
description: 撰寫、組織與審校專案系統知識庫文檔（docs/ 之全域總覽、主題手冊與 DESIGN_NOTES 設計備忘）。觸發情境：查閱或更新 docs/ 知識庫文檔，或執行結案知識庫對齊審查前。
---

# 專案知識庫架構與治理標準 (Standards: Docs)

本技能定義「系統知識庫（`@{path}("workflow.docs://")`）」與「執行過程紀錄（`@{path}("workflow.plans://")`）」的職責分界、領域無關知識庫分層結構，以及查閱／撰寫知識庫文檔之標準作業程序。

---

## 1. 核心定位：過程紀錄與現況 SSOT 分離

專案嚴格區分「過程導向的計畫紀錄」與「狀態導向的系統知識庫」，切勿混用：

| 系統 | 語意定位 | 職責與生命週期 | 內容性質 |
| :--- | :--- | :--- | :--- |
| **過程紀錄帳本** | `@{path}("workflow.plans://")` / `@{path}("workflow.archived://")` | 記錄探索、決策與任務推進；**結案歸檔後永久凍結唯讀** | 過程導向、`DR` 決策脈絡與 `plan.md` 帳本（由 `@{skill}("plan")` 管轄） |
| **系統知識庫** | `@{path}("workflow.docs://")` | 記錄現況事實、結構邊界與防坑備忘；**隨實體資產持續演進** | 狀態導向、唯一現況真理（SSOT）、契約與操作指引（由本技能管轄） |

> [!IMPORTANT]
> **知識庫只陳述客觀現況與關鍵邊界，不記錄過程爭辯或修訂流水帳。** 歷史脈絡保留於已歸檔之 `@{path}("workflow.archived://")` 計畫目錄。

---

## 2. 領域無關知識庫三層載體結構

知識庫按 `<Category>`（業務領域、主題分類或多層命名空間）分層組織，保持入口精簡不膨脹：

| 載體層級 | 標準路徑 | 職責定位 | 維護守門條件 |
| :--- | :--- | :--- | :--- |
| **全域總覽層 (Overview)** | `docs/_project/*.md`（如 `OVERVIEW.md` / `ARCHITECTURE.md`） | 專案全域定位、名詞辭典、宏觀邊界與跨分類地圖 | 變更全域定位、核心概念或跨領域邊界時同步更新 |
| **分類概覽與專題層 (Topic)** | `docs/<Category>/README.md`<br>`docs/<Category>/[topic].md` | `README.md` 保持精簡入口與速查；複雜跨實體機制、狀態流轉或長篇操作規則拆至獨立 `[topic].md` | 修改該領域規則、流程、組態或操作指引時更新 |
| **防膨脹設計備忘層 (`DESIGN_NOTES.md`)** | `docs/<Category>/DESIGN_NOTES.md` | 集中收錄反直覺妥協、歷史取捨不變量與高風險防坑邊界（編號 `DN-XX` + `[!CAUTION]`） | 異動複雜既有領域前必讀；新增不可打破之防坑約束時登記 |

---

## 3. 查閱與撰寫分流 SOP（按需載入作者指南）

- **情境 A：僅需「閱讀／檢索」既有知識庫**：
  1. 先查 `docs/_project/` 全域總覽或目標領域之 `docs/<Category>/README.md` 定位脈絡。
  2. 異動既有複雜領域前，**優先檢查該分類下是否存在 `DESIGN_NOTES.md`**，避免誤改已知不變量或踩入防坑邊界。
- **情境 B：需要「撰寫／新增／修改」知識庫文檔，或執行結案文檔對齊審查**：
  - **[!] 強制按需載入**：動筆前**必須先讀取 [author_guide_and_checklist.md](./references/author_guide_and_checklist.md)**，遵循 Q1–Q5 歸屬決策樹、相對路徑超連結、Mermaid 圖表優先級、YAML Frontmatter Schema 與 5 項自檢清單。

---

## 4. 領域文檔規範擴充

@{slot}("STANDARDS_DOCS_DOMAIN_GUIDES")

---

## 常見踩坑指南 (Gotchas)

- **嚴禁把「過程修訂流水帳」寫進 `@{path}("workflow.docs://")` 主文檔**：知識庫只描述「當前現況（Status-Oriented）」，勿在 `README.md` 堆砌「某日把舊版改成新版」之過程流水帳（歷史追溯以歸檔計畫目錄為準）。
- **嚴禁把長篇細節全塞進 `README.md` 導致入口膨脹**：當單一機制或規則超過 1 頁或涉及多階段狀態流轉時，應拆出獨立 `docs/<Category>/[topic].md` 並於 `README.md` 建立相對連結。
- **嚴禁在修改既有複雜領域前漏讀 `DESIGN_NOTES.md`**：反直覺防坑設計與不變量集中於此，動手前先查閱可避免重蹈覆轍。
