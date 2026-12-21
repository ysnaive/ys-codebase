# 專案文檔撰寫與作者指引 (Author Guide & Checklist)

本手冊供撰寫、修改或審校知識庫文檔時按需載入，提供歸屬判定樹、中觀專題手冊定義、雙層交付模型、排版規範與 5 項自檢清單。

## 目錄 (Contents)

- [1. 文檔歸屬判定樹 (Q1–Q5 Decision Tree)](#1-文檔歸屬判定樹-q1q5-decision-tree)
- [2. 中觀專題手冊 5 大抽象情境 (Topic Archetypes)](#2-中觀專題手冊-5-大抽象情境-topic-archetypes)
- [3. 雙層文檔交付生命週期 (2-Tier Lifecycle)](#3-雙層文檔交付生命週期-2-tier-lifecycle)
- [4. 文檔撰寫實作規範](#4-文檔撰寫實作規範)
- [5. 文檔更新 5 項自我核對清單 (Checklist)](#5-文檔更新-5-項自我核對清單-checklist)

---

## 1. 文檔歸屬判定樹 (Q1–Q5 Decision Tree)

- **Q1：這是「歷史探索過程」還是「當前系統事實」？**
  - 探索 / 任務 / 爭辯 → 歸入 `@{path}("workflow.plans://")`（結案後凍結歸檔）
  - 當前系統事實 → 進入 **Q2**
- **Q2：這是「全域宏觀拓撲」還是「特定分類 (`<Category>`)」？**
  - 全域宏觀 → 歸入 `docs/_project/*.md`
  - 特定分類或領域路徑（如 `core`、`Render/Layout`）→ 進入 **Q3**
- **Q3：這是「單一介面微觀簽名」還是「多實體協同／流向／機制」？**
  - 單一介面簽名與契約 → 歸入 **源碼公開介面 Docstrings**
  - 跨實體協同、資料流或狀態機制 → 進入 **Q4**
- **Q4：內部機制是否涉及「狀態轉換／多階段管線／超過 1 頁」？**
  - 否（極簡介面或單純轉發）→ 歸入 `docs/<Category>/README.md`
  - 是（具中觀動態機制）→ 歸入 `docs/<Category>/[topic].md`（獨立專題手冊）
- **Q5：是否包含「反直覺妥協／Workaround／效能或平台硬體限制」？**
  - 是 → 歸入 `docs/<Category>/DESIGN_NOTES.md`（登記 `DN-XX` + `[!CAUTION]`）

---

## 2. 中觀專題手冊 5 大抽象情境 (Topic Archetypes)

獨立專題手冊（`docs/<Category>/[topic].md`）解決「Docstrings 放不下、README 裝不下」的中觀架構斷層：

| 抽象情境 (Archetype) | 本質特徵與典型範例 | 專題手冊涵蓋重點 |
| :--- | :--- | :--- |
| **① 多物件協同與時序** | 跨類別協同控制流（如編譯器多階段解算、Hook 調度） | 實體職責清冊、垂直 Mermaid 循序圖、例外傳遞路徑 |
| **② 複雜狀態空間與轉換** | ≥ 3 狀態轉移、超時或回滾（如排程器 FSM、連線生命週期） | 狀態轉移矩陣、Mermaid 狀態圖、邊界防禦不變量 |
| **③ 資料處理管線與轉換** | 多階段過濾、加工與物化流水線（如 AST 解析、巨集編譯） | 管線階段流向圖、各 Stage I/O 契約、極值防禦限制 |
| **④ 協議與通訊契約** | 跨程序 IPC、RPC 或通訊協議（如 CLI 協議、Daemon 通訊） | 封包 Header/Payload Schema、握手心跳、版本相容保證 |
| **⑤ 並發與資源治理** | 多執行緒、鎖粒度、資源池化與快取淘汰策略 | 鎖粒度模型、快取一致性策略、資源清理生命週期 |

---

## 3. 雙層文檔交付生命週期 (2-Tier Lifecycle)

本系統採用精簡的**雙層文檔對齊模型**（無強制專案根目錄全域變更日誌，歷史追蹤以歸檔計畫 `@{path}("workflow.archived://")` 為唯一脈絡）：

- **中觀層（知識庫 `@{path}("workflow.docs://")`）**：分類手冊 `<Category>/README.md`、獨立專題手冊 `<Category>/[topic].md` 與反直覺設計備忘 `<Category>/DESIGN_NOTES.md`。
- **微觀層（源碼公開介面註解）**：Public API Docstrings、型別契約與複雜演算法 Why-Driven 行內動機註解。
- **生命週期對齊**：規劃階段預先盤點受影響之知識庫與介面清單 → 實作階段隨源碼同步更新 → 結案審查 1:1 核對雙層交付，任一項缺漏則阻斷結案。

---

## 4. 文檔撰寫實作規範

### 4.1 超連結規範：可點擊性優先 (Clickability First)
- 文檔內超連結**一律使用相對於當前檔案的標準相對路徑**（如 `[全域架構](../_project/ARCHITECTURE.md)`、`[管線設計](./pipeline.md)`），確保跨平台 IDE 原生可點擊跳轉。
- **嚴禁硬編碼主機絕對路徑**（如 `/workspace/...` 或 `C:\...`）。

### 4.2 圖表排版優先級
`Markdown 表格 > 垂直排版 Mermaid (TD / TB) > 橫向 Mermaid (LR) > 純文字 ASCII 圖`
> 終端輸出禁止 Mermaid；`.md` 文檔本體鼓勵使用垂直排版 Mermaid (TD)。

### 4.3 YAML Frontmatter 標準 Schema
```yaml
---
target: "Core/Config"
doc_type: "readme | topic | design_notes | overview"
status: "draft | active | deprecated | archived"
source_paths:
  - "src/<module>/config.py"
related_docs:
  - "../_project/ARCHITECTURE.md"
last_updated: "YYYY-MM-DD"
---
```

### 4.4 知識點提煉與 Alert 等級矩陣
| Alert 等級 | 使用場景 |
| :--- | :--- |
| `[!CAUTION]` | 可能導致重大 Bug、崩潰、資料損壞或安全風險之關鍵坑點 |
| `[!WARNING]` | 常見誤用模式，影響穩定度、相容性或效能之注意事項 |
| `[!NOTE]` | 非顯而易見但重要的設計背景（解釋 Why） |
| `[!TIP]` | 推薦的最佳實踐與調用技巧 |

---

## 5. 文檔更新 5 項自我核對清單 (Checklist)

- [ ] **1. 現況事實確認 (SSOT vs. Process)**：內容僅陳述當前客觀架構與合約，無歷史爭辯或未實現之未來式描寫。
- [ ] **2. 抽象維度歸屬**：符合 7 大維度之一，`<Category>/README.md` 維持精簡概覽，中觀複雜機制已抽至 `[topic].md`。
- [ ] **3. 可點擊性與相對路徑**：所有連結均為有效相對路徑，無死鏈、無廢棄敘述、無主機絕對路徑污染。
- [ ] **4. 防坑邊界留痕 (`DN-XX`)**：反直覺妥協、繞道方案與關鍵不變量已登記於 `DESIGN_NOTES.md` 並標註 `[!CAUTION]`。
- [ ] **5. 雙層交付對齊**：中觀知識庫（`docs/`）與微觀源碼公開介面 Docstrings / 型別契約 100% 同步對齊。
