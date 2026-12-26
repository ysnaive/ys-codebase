# 跨語言五維度靜態診斷矩陣與嚴重度判準 (Diagnostic Matrix)

本指南定義 @{skill}("code-audit") 在 `aw.research@code-audit` 產出 `R{NN}_code-audit.md` 時，對照 `@{path}("aw.standard://CodeQualityStandards.md")` 之三級嚴重度判準與 `D1~D5` 跨語言診斷矩陣。

## 1. 三級嚴重度判準與零處方榮譽結案守門

- **`P0（高危破窗／正交職責混雜與資源競爭隱患）`**：
  - 循環依賴、跨模組篡改私有狀態、靜默吞錯、外部資源（檔案句柄／鎖／子進程管道）未於異常或超時路徑確定性釋放、錯誤調用契約、繞過核心路徑或安全抽象層、或**單檔同時混雜多個正交變更軸線（違反 CCP/SRP，如協定解析 + 業務狀態機 + UI 渲染）**。
  - **反行數教條鐵律（Orthogonality over LOC）**：檔案或函式行數僅為初步探索參考，絕非 `P0` 或 `S6` 定罪依據；共享同一把交易鎖之狀態機或針對同一累加器之線性檢查管線，即使行數較多亦不屬 `D1/P0` 缺陷，嚴禁強拆。
- **`P1（結構耦合／可維護性阻礙）`**：
  - 公開方法混雜宏觀編排與底層細節（違反 SLAP）、大量假性實例方法未讀寫狀態或 `S2` 抽離後殘留 1 行轉發殼、跨方法重複同構骨架、縮排超過 3 層（Arrow Anti-pattern）、長參數列或裸字典跨階段傳遞狀態（含跨 `partial class` 散落共享私有快取欄位）、或經雙重查證確認 0 引用之死代碼。
- **`P2（局部異味／可讀性打磨）`**：
  - 散落魔術常數、可用階段函式名取代之段落分隔註解、生產註解殘留工單／審計編號、冗餘中間變數或過時註解塊。

> [!IMPORTANT]
> **零 P0/P1 收斂榮譽結案守門（Convergence Stop-Loss Gate）**：  
> 若受檢目標高度內聚且檢出 **`P0 = 0` 且 `P1 = 0`**（僅餘零星 `P2`），必須誠實標記各維度為 `Pass`，並於 `§3` 直接建議維持現狀結案。嚴禁為湊處方而違反防過度設計紅線強拆檔案或疊加抽象層。

## 2. `D1 ~ D5` 審計探針與重構索引（完整定義見 `@{path}("aw.standard://CodeQualityStandards.md")` §2）

| 維度 | 核心審查焦點 | 對應 AST / 靜態探針 | 對應策略 |
| :---: | :--- | :--- | :---: |
| **`D1`** | 正交變更軸線混雜（SRP/CCP）、SLAP、假性實例方法與 `partial` 跨檔私有欄位 | `@{task}("ast.query_nodes") --min-lines`、`@{task}("ast.outline") [-m]` | `S1`, `S2`, `S5`, `S6` |
| **`D2`** | 循環依賴（ADP）、`S2`/`S6` 1 行轉發殼、`Mode A` 相容別名與 0 引用死代碼 | `@{task}("ast.query_nodes") --orphans-only` + @{skill}("manual-ast") `@{task}("ast.refs")` + `@{locale}("agent_tool.grep_search")` 雙重查證（排除 POCO／泛型／多型／反射引用） | `S2`, `S6` |
| **`D3`** | 縮排深度（`<= 3` 層，對齊標準）、長程序與跨方法重複骨架 | `@{task}("ast.outline")` + 目標方法 `@{task}("ast.slice_parts")` | `S1`, `S3`, `S4` |
| **`D4`** | 超過 5~6 散裝參數／裸字典傳參、吞錯與鎖／句柄／子進程資源洩漏 | 公開契約 `@{task}("ast.slice_parts") -p signature` 與異常／資源路徑實讀 | `S3`, `S5` |
| **`D5`** | 繞過基礎設施抽象、散落魔術常數、工單編號註解與核心反向依賴 | 全文檢索工單標籤（`FR-XX`/`DR-XX`/`D1`）與專案專屬 `CODE_AUDIT_STANDARDS` | `S5`, `S6` |

## 3. `R{NN}_code-audit.md` 建議內容組織 (`aw.research@code-audit`)

`aw.research` 採 **3 節自由正文模板**（`@{path}("aw.template://RXX_research_report.tmpl.md")`），`§2` 依受審範圍自由排版，建議涵蓋以下核心要點：

- **`§1 背景與調研目標`**：鎖定範圍（`File`/`Module`/`Project`）、`Mode A/B`、執行軌道、分片清單與 `P0/P1/P2` 判準。
- **`§2 核心分析與實證評估`**（自由組織子章節）：
  - `D1~D5` 分級診斷表（`檔案:行號 | 維度 | P0/P1/P2 | 結構病徵 | 對應 S1~S6 策略`）。
  - 公開契約邊界與雙重查證後確認之 `D2` 死碼／無外部引用內部函式清單。
  - `S1~S6` 無損處方與 `analyze`（§2）假陽性反詰／跨模組呼叫端影響核查結論。
- **`§3 結論與後續建議`**：`P0/P1/P2` 總結與建議後續串接方式（`aw.revision` / `code.full` / `aw.batch` / `aw.todo` / `aw.close`，或另轉記 @{skill}("todo") / @{skill}("roadmap")；`P0=0, P1=0` 優先建議維持現狀結案），保留 `- [ ]` 待開發者確認。
