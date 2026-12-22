# 專案知識庫撰寫與作者指引 (Author Guide & Checklist)

本手冊供撰寫、修改或審校 `@{path}("workflow.docs://")` 知識庫文檔時按需載入，提供 Q1–Q5 歸屬判定樹、專題拆解與防膨脹結構、超連結與圖表規範、YAML Frontmatter Schema 及 5 項自檢清單。

## 目錄 (Contents)

- [1. 文檔歸屬判定樹 (Q1–Q5 Decision Tree)](#1-文檔歸屬判定樹-q1q5-decision-tree)
- [2. 專題拆解與防膨脹原則 (Overview / Topic / Design Notes)](#2-專題拆解與防膨脹原則-overview--topic--design-notes)
- [3. 文檔撰寫實作規範](#3-文檔撰寫實作規範)
- [4. 文檔更新 5 項自我核對清單 (Checklist)](#4-文檔更新-5-項自我核對清單-checklist)

---

## 1. 文檔歸屬判定樹 (Q1–Q5 Decision Tree)

- **Q1：這是「歷史探索過程」還是「當前系統事實」？**
  - 探索、任務排程、決策爭辯 → 歸入 `@{path}("workflow.plans://")`（結案後凍結歸檔至 `@{path}("workflow.archived://")`）
  - 當前客觀事實與規則 → 進入 **Q2**
- **Q2：這是「全域宏觀總覽」還是「特定領域分類 (`<Category>`)」？**
  - 全域宏觀定位、名詞表或跨分類地圖 → 歸入 `docs/_project/*.md`
  - 特定領域或子主題路徑 → 進入 **Q3**
- **Q3：這是「領域專屬原始資產內聯說明」還是「跨實體協同／流程／契約」？**
  - 依附於單一具體資產之微觀契約或備註 → 隨原資產就地維護（遵循所屬領域擴充規範）
  - 跨實體協同、規則矩陣、資料流或操作指引 → 進入 **Q4**
- **Q4：內容是否涉及「多階段流轉／複雜狀態空間／超過 1 頁」？**
  - 否（精簡概覽、快速導覽或簡短契約）→ 歸入 `docs/<Category>/README.md`
  - 是（具中觀動態機制或詳盡規則）→ 歸入 `docs/<Category>/[topic].md`（獨立專題手冊）
- **Q5：是否包含「反直覺妥協／權宜對策／不可打破之防坑不變量」？**
  - 是 → 歸入 `docs/<Category>/DESIGN_NOTES.md`（登記 `DN-XX` + `[!CAUTION]`）

---

## 2. 專題拆解與防膨脹原則 (Overview / Topic / Design Notes)

為避免 `README.md` 淪為難以檢索的萬言書，遵循以下三層分流：

1. **概覽入口 (`README.md`)**：聚焦職責邊界（做與不做）、核心名詞表、快速操作速查與通往各 `[topic].md` 的相對連結導航。
2. **獨立專題 (`[topic].md`)**：收錄跨實體時序互動、多狀態轉移矩陣、多階段流水線契約、跨端協議或資源治理規則；保持「結論與表格優先、少冗言」。
3. **防坑備忘 (`DESIGN_NOTES.md`)**：以編號 `DN-01`、`DN-02`... 條列「為何如此設計（Why）」、「若誤改會觸發何種失效」與必要之歸檔計畫溯源連結。

---

## 3. 文檔撰寫實作規範

### 3.1 超連結規範：可點擊性優先 (Clickability First)
- 文檔內超連結**一律使用相對於當前檔案的標準 POSIX 相對路徑**（如 `[全域總覽](../_project/OVERVIEW.md)`、`[專題手冊](./topic.md)`），確保跨平台工具皆可原生點擊跳轉。
- **嚴禁硬編碼主機絕對路徑**（如 `/workspace/...`、`C:\...` 或 `file:///`）。

### 3.2 圖表排版優先級與 Mermaid 規則
`Markdown 表格 > 垂直排版 Mermaid (TD / TB) > 橫向 Mermaid (LR) > 純文字 ASCII 圖`
- 終端輸出禁止 Mermaid；`.md` 文檔本體鼓勵使用垂直排版 Mermaid（`flowchart TD`、`sequenceDiagram`、`stateDiagram-v2` 等），含特殊符號（如括號）之節點標籤須加雙引號包覆。

### 3.3 YAML Frontmatter 標準 Schema
```yaml
---
target: "<Category/Subtopic>"
doc_type: "overview | readme | topic | design_notes"
status: "draft | active | deprecated | archived"
related_docs:
  - "../_project/OVERVIEW.md"
last_updated: "YYYY-MM-DD"
---
```

### 3.4 知識點提煉與 Alert 等級矩陣
| Alert 等級 | 使用場景 |
| :--- | :--- |
| `[!CAUTION]` | 可能導致嚴重錯誤、資料損壞、不可逆副作用或安全風險之關鍵坑點 |
| `[!WARNING]` | 常見誤用模式，影響穩定度、相容性或一致性的注意事項 |
| `[!NOTE]` | 非顯而易見但重要的設計背景（解釋 Why） |
| `[!TIP]` | 推薦的最佳實踐與操作技巧 |

---

## 4. 文檔更新 5 項自我核對清單 (Checklist)

- [ ] **1. 現況事實確認 (SSOT vs. Process)**：內容僅陳述當前客觀現況與契約，無歷史過程爭辯或未落地之未來式描寫。
- [ ] **2. 歸屬與防膨脹結構**：已通過 Q1–Q5 判定歸屬，`README.md` 維持精簡概覽，複雜中觀機制已抽至 `[topic].md`。
- [ ] **3. 可點擊性與相對路徑**：所有超連結均為有效相對路徑，無死鏈、無廢棄敘述、無主機絕對路徑污染。
- [ ] **4. 防坑邊界留痕 (`DN-XX`)**：反直覺妥協、權宜對策與關鍵不變量已登記於 `DESIGN_NOTES.md` 並標註 `[!CAUTION]`。
- [ ] **5. 事實與領域對齊**：知識庫內容與當前專案實際資產、規則契約及已啟用領域文檔規範 100% 一致。
