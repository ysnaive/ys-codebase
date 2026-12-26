---
name: standards-docs
description: 撰寫、組織與審校專案系統知識庫文檔（kdb.docs:// 通用現況原則、YAML Frontmatter 開放標籤契約與領域擴充規範）。觸發情境：查閱或更新專案系統知識庫文檔，或執行結案知識庫對齊審查前。
---

# 專案知識庫通用治理與撰寫標準 (Standards: Docs)

本技能由 `knowledge-db` 提供，定義**領域無關**之系統知識庫（`@{path}("kdb.docs://")`）核心治理原則、YAML Frontmatter 開放標籤契約與靜態檢核流程；具體領域的文檔分類（`doc_types`）、目錄組織與伴生規則由已安裝領域模組於 §4 注入。

---

## 1. 核心定位：現況真理 (SSOT) 與過程紀錄分離

| 載體 | 語意定位 | 職責與生命週期 | 內容性質 |
| :--- | :--- | :--- | :--- |
| **系統知識庫** | `@{path}("kdb.docs://")` | 記錄專案現況事實、結構契約與操作指引；**隨實體資產持續演進** | 狀態導向、唯一現況真理（SSOT），受 `knowledge-db` 靜態治理 |
| **過程紀錄帳本** | @{if.begin}(module="agents-workflow")`@{path}("aw.plans://")` / `@{path}("aw.archived://")`@{if.else}()專案過程紀錄目錄@{if.end}() | 記錄探索、決策爭辯與任務推進；**結案歸檔後凍結唯讀** | 過程導向、決策脈絡與執行帳本 |

> [!IMPORTANT]
> **知識庫只陳述客觀現況與關鍵邊界，不記錄過程爭辯、臨時工單編號或修訂流水帳。**

---

## 2. Frontmatter 開放標籤契約與靜態治理 (`knowledge-db`)

1. **託管簽章分流**：頂部 YAML Frontmatter 含 `doc_type`、`source_paths` 或 `related_docs` 任一鍵即納入 `managed_docs`，否則歸入 `unmanaged_docs`（零報錯）。
2. **`doc_type` 開放標籤模型**：`knowledge-db` 本身不綁定任何領域 `doc_type`（`doc_types: []`）；`doc_type` 須為非空字串，標準分類由下游領域模組或專案 `config://knowledge-db/contribute.json` 貢獻，未註冊之自訂 `doc_type` 照實作為標籤載入且不觸發 `D1` 報錯。
3. **雙層檢核管線**：更新託管 `.md` 後執行 `@{task}("knowledge-db.docs_check")` 驗證 `D1`–`D4`（標頭格式、`source_paths`、`related_docs`／相對連結與 GFM 錨點、AST 符號錨點）及已註冊之下游 `checkers` 規則（詳見 @{skill}("manual-kdb")）。

---

## 3. 查閱與撰寫分流 SOP（按需載入作者指南）

- **情境 A（僅查閱／檢索）**：透過 `@{task}("knowledge-db.docs_list") --scope=managed` 定位目標託管文檔，遇專有名詞搭配 `@{task}("knowledge-db.means")` 核對領域詞典。
- **情境 B（撰寫／新增／修改／結案對齊）**：
  - **[!] 強制按需載入**：動筆前**必須先讀取 [author_guide_and_checklist.md](./references/author_guide_and_checklist.md)**，遵循相對路徑超連結、圖表排版優先級、Frontmatter 通用骨架與 5 項自檢清單。

---

## 4. 領域文檔規範與分類擴充

@{slot}("STANDARDS_DOCS_DOMAIN_GUIDES")
