# Phase 02：架構設計與影響面盤點契約 (`code.p02`)

本手冊定義 `code.p02` 階段之模組拓撲設計、破壞性簽名呼叫端盤點、圖表排版優先序與分檔模式 `P06` 草案同步初始化契約。

```markdown
code.p02 執行檢核表：
- [ ] 1. 對照 P01 所有 FR/EC/NFR，確認每項皆有明確架構組件、單向依賴邊界與 ADR 承接@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)，並顯式完成「測試策略歸類」@{if.end}()
- [ ] 2. 若涉公開簽名修改或移除，先遵循 manual-ast 盤點全空間呼叫端影響面再撰寫 P02_architecture_plan.md
- [ ] 3. (逐項分檔模式) 同步依 P06_test_plan.tmpl.md 建立 P06_test_plan.md 草案@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)預排 FT/ET/RT@{if.else}()預排建置與手測項目@{if.end}()
- [ ] 4. 執行 @{task}("agents-workflow.plan_check") 過站，呈遞極簡狀態卡並立即 End Turn
```

## 1. 產物載體與分檔伴隨契約

- **載體**：
  - **逐項分檔模式**：撰寫 `P02_architecture_plan.md`（範本 `@{path}("aw.template://P02_architecture_plan.tmpl.md")`），並**強制同步初始化伴隨草案 `P06_test_plan.md`**（範本 `@{path}("aw.template://P06_test_plan.tmpl.md")`），@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)預先將 `FR-XX` → `FT-XX`、`EC-XX` → `ET-XX` 與回歸測試 `RT-01` 填入 `§1`@{if.else}()預先將建置／靜態檢查與手測核對項目 `VR-01` 填入 `§1`@{if.end}()（缺檔將被 `gate_p02` 以 `COMPANION` 退件）。
  - **連續推進模式 (@{skill}("auto"))**：撰寫 `P{XX}-{YY}_auto.md` `§2`，免預建空白 `P06_test_plan.md`（待實作與測試完成後於 `code.p06` 一次落檔）。

## 2. 架構設計與強制影響面盤點

- **單向依賴拓撲 (Acyclic DAG)**：清楚劃分組件職責與分層邊界，嚴禁引入循環依賴或底層模組反向耦合上層選配模組。
- **破壞性簽名變更強制呼叫端盤點**：凡涉及移除、重命名或變更既有公開類別、建構子、函式、屬性或事件簽名，填寫受影響檔案清單前**必須先遵循 @{skill}("manual-ast") 執行 `@{task}("ast.impact")`、`@{task}("ast.callers")` 與 `@{task}("ast.refs")` 並搭配全文檢索盤點全空間呼叫端**（涵蓋生產碼、測試與範例空間），嚴禁憑記憶列舉導致實作期編譯返工。
- **架構決策紀錄 (`ADR-XX` / `[P02:DR-XX]`)**：承接上游 `FR/EC/NFR` 記錄關鍵架構選型、狀態機邊界與快取／一致性取捨。
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- **測試策略歸類（必填，對齊 @{skill}("standards-testing") `§2`）**：於 `P02` 顯式歸類本次任務屬「既有業務 Bug 修正／既有業務功能擴充／新建業務／行為等價重構與效能優化／純文檔組態」哪一類，並列出實際目標測試檔路徑與預計補測重點（嚴禁僅寫 `tests/.../*` 萬用字元）。
@{if.end}()

## 3. 圖表排版優先級與 Mermaid 防呆

- **排版優先序**：
  $$\text{Markdown 表格} \succ \text{垂直 Mermaid (TD / TB)} \succ \text{橫向 Mermaid (LR)} \succ \text{純文字 ASCII 表格}$$
- **Mermaid 語法防呆**：節點標籤若含括號、方括號或特殊符號，強制以雙引號包覆（例：`id["Label (Extra Info)"]`），並避免 HTML 標籤。

@{slot}("CODE_P02_GUIDES")

## 4. Phase 02 結束 Checkpoint

實機跑過 `@{task}("agents-workflow.plan_check")` 後，對話僅呈遞極簡狀態卡並**立即 End Turn**：

```markdown
### 🏗️ code.p02 架構設計已落檔
- **產出文件**：`plans/{plan_name}/P02_architecture_plan.md`、`P06_test_plan.md`（草案；帳本：`plan.md`）
- **架構摘要**：組件邊界與依賴方向摘要 / 關鍵決策 `ADR-XX` / 預排測試 `[N]` 項
- **待確認事項**：請確認架構拓撲與影響檔案清單，是否推進至 `code.p03`（API 契約規格）？
```
