# 專案知識庫通用撰寫與自檢指引 (Author Guide & Checklist)

本手冊供撰寫、修改或審校 `@{path}("kdb.docs://")` 知識庫文檔時按需載入，提供領域無關之超連結規範、圖表優先級、YAML Frontmatter 通用骨架與 5 項自檢清單（具體領域之 `doc_type` 分類與目錄慣例依 @{skill}("standards-docs") §4 領域擴充執行）。

---

## 1. 文檔撰寫實作規範

### 1.1 超連結規範：可點擊性優先 (Clickability First)
- 文檔內超連結與 `related_docs` **一律使用相對於當前檔案的標準 POSIX 相對路徑**（如 `[總覽](./OVERVIEW.md)`、`[關聯專題](../other/guide.md)`），確保跨平台工具原生點擊跳轉。
- **嚴禁硬編碼主機絕對路徑**（如 `/workspace/...`、`C:\...` 或 `file:///`）。

### 1.2 圖表排版優先級與 Mermaid 規則
`Markdown 表格 > 垂直排版 Mermaid (TD / TB) > 橫向 Mermaid (LR) > 純文字 ASCII 圖`
- 終端輸出禁止 Mermaid；`.md` 文檔本體鼓勵使用垂直排版 Mermaid（`flowchart TD`、`sequenceDiagram`、`stateDiagram-v2` 等），含特殊符號（如括號）之節點標籤須加雙引號包覆。

### 1.3 YAML Frontmatter 通用中繼資料格式
```yaml
---
doc_type: "<domain.type 或自訂開放標籤>"
status: "draft | active | deprecated | archived"
source_paths:                # 選填：綁定本檔涵蓋之第一方資產路徑（無對應資產可省略）
  - "<第一方資產路徑>"
related_docs:                # 選填：相關文檔之相對路徑（可附 #anchor）
  - "./RELATED.md"
last_updated: "YYYY-MM-DD"
---
```
> `doc_type` 採開放標籤模型：必填且為非空字串，優先選用已安裝領域模組註冊之 `contributes.knowledge-db.doc_types`（見 @{skill}("standards-docs") §4），未註冊之自訂值亦照實當作標籤載入。

### 1.4 知識點提煉與 Alert 等級矩陣
| Alert 等級 | 使用場景 |
| :--- | :--- |
| `[!CAUTION]` | 可能導致嚴重錯誤、資料損壞、不可逆副作用或安全風險之關鍵坑點 |
| `[!WARNING]` | 常見誤用模式，影響穩定度、相容性或一致性的注意事項 |
| `[!NOTE]` | 非顯而易見但重要的設計背景（解釋 Why） |
| `[!TIP]` | 推薦的最佳實踐與操作技巧 |

---

## 2. 文檔更新 5 項自我核對清單 (Checklist)

- [ ] **1. 現況事實確認 (SSOT vs. Process)**：內容僅陳述當前客觀現況與契約，無歷史過程爭辯、臨時工單編號或未落地之未來式描寫。
- [ ] **2. 領域歸屬與分類對齊**：已依 @{skill}("standards-docs") §4 所掛載之領域規範選用正確 `doc_type`、讀者視角與存放位置。
- [ ] **3. 可點擊性與相對路徑**：所有超連結與 `related_docs` 均為有效相對路徑，無死鏈、無廢棄敘述、無主機絕對路徑污染。
- [ ] **4. 資訊密度與防膨脹**：避免複製貼上大段原始實作，以契約表、規則矩陣與精煉圖表呈現核心邊界。
- [ ] **5. Frontmatter 與靜態檢核全綠**：核對 `source_paths`、`related_docs`、`last_updated` 與最新資產一致，並執行 `@{task}("knowledge-db.docs_check")` 確認 `D1`–`D4` 及已註冊下游 `checkers` 零錯誤。
