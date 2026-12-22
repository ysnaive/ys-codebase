# 軟體實證調研差量查證手冊 (`code.research`)

`code.research` 繼承基座 `aw.research` 五步認知骨架（`R{NN}_{topic}.md`，範本 `@{path}("template://RXX_research_report.tmpl.md")`），並透過頂層 `wires` 差量織入兩道軟體工程硬檢核，確保技術選型與架構設計100% 立足於第一手源碼與呼叫端事實。

## 1. 執行拓撲與兩道軟體差量節點

完整 7 步執行序列：`aw.research_frame` → `aw.research_evidence` → **`code.r_verify_api`** → `aw.research_analyze` → `aw.research_challenge` → **`code.r_impact`** → `aw.research_conclude`。

### 節點 A：`code.r_verify_api`（`§2` 內外部實際 API 與既有源碼基線核實）

- **守門硬條件 (`gate_r_verify_api`)**：必須於 `## 2.` 內建立標題包含 **`API`** 關鍵字之子節（建議命名：`### 2.2 內外部實際 API 與源碼基線核實`），不得含佔位符。
- **核心查證動作**：
  1. **內部既有資產盤點**：遵循 @{skill}("code-exploration") 透過 `@{task}("ast.query_nodes")`、`@{task}("ast.outline")` 與 `@{task}("ast.slice_parts")` 搭配全文查詢盤點倉庫內可復用之既有類別、工具函式與組態契約，杜絕未查先造輪子。
  2. **外部／標準庫實證**：核實第三方套件或標準庫在當前執行環境之真實函式簽名、預設值、版本行為與例外語意，嚴禁憑記憶臆測。
- **生產零污染與 `poc/` 隔離鐵律**：調研階段**嚴禁塗改任何生產源碼空間**；若需微原型（PoC）或效能基準實測，一律隔離於計畫目錄下之 `poc/` 子目錄，並將實測數據摘錄回 `§2`。

### 節點 B：`code.r_impact`（`§4` 架構相容性與呼叫端衝擊預檢）

- **守門硬條件 (`gate_r_impact`)**：必須於 `## 4.` 內建立標題包含 **`衝擊`** 關鍵字之子節（建議命名：`### 4.2 架構相容性與呼叫端衝擊預檢`）。
- **核心查證動作**：
  1. **依賴拓撲與爆炸半徑**：遵循 @{skill}("code-exploration") 透過 `@{task}("ast.impact")`、`@{task}("ast.hierarchy")` 與 `@{task}("ast.refs")` 盤點受影響模組之依賴 DAG、所有公開介面之跨模組與測試呼叫端清單、以及是否會破壞相容性或引入循環依賴。
  2. **工作流升級尺度定錨**：依衝擊尺度於 `§4`/`§5` 明確建議出口 ① 應採之實施軌道——單步 `<= 100 LOC` 且 0 API／0 跨模組新依賴走 `@{task}("agents-workflow.plan_add") aw.revision`；涉公開契約或中大型研發走 `@{task}("agents-workflow.plan_add") code.full`；跨多模組重構或巨型專案拆母傘 `sub_XX`。

@{slot}("CODE_RESEARCH_GUIDES")

## 2. 收斂與三出口流轉

- 完成 `§5` 並由開發者拍板勾選 `- [x]` 後執行 `@{task}("agents-workflow.plan_check")` 全綠過關：
  - **出口 ① 立即實施**：於同計畫執行 `@{task}("agents-workflow.plan_add") aw.revision` 或 `@{task}("agents-workflow.plan_add") code.full`。
  - **出口 ② 轉入儲備**：登錄至 @{skill}("roadmap") 或 @{skill}("todo")。
  - **出口 ③ 維持現狀結案**：保留 `R{NN}` 實證結論歸檔備查。
- **存量重構專項分流**：若命題屬既有生產代碼結構重構或存量 `tests/` 歸戶純化，請改由 @{skill}("code-optimizer") 或 @{skill}("test-optimizer") 驅動。
