# 非阻斷延後議題清單 (Deferred Issues)

> **建立日期**：2026-12-28  
> **狀態帳本**：[plan.md](./plan.md)  

> **雙軌熔斷分流紀律**：凡於 `aw.batch` 子計畫巡航期間遭遇之**非阻斷性異常**（已確認不影響後續子計畫契約、依賴或全局正確性），依序編號 `DI-01`、`DI-02`... 登記於本檔後跳過該問題繼續巡航，統一留待母計畫 `aw.batch-review` 由開發者裁決處置。若遭遇**阻斷性異常**，嚴禁寫入本檔繞道，必須立即停手請示裁決。

---

## 1. 非阻斷延後項總覽表 (Deferred Issues Summary)

| 編號 | 來源子計畫 | 異常摘要 | 非阻斷判定依據 | 建議處置 |
| :---: | :--- | :--- | :--- | :--- |
| DI-01 | `sub_03_skill_precision_polish` | `yscb/source/agents-workflow/agents_workflow/builtins_macros.py` (`eval_macro_workflows_catalog` L1119–L1135) 仍以中文硬編碼產出 `plan/references/workflow-catalog.md` 之 Markdown 表頭與參數狀態詞（`標準工作流`/`獨立步階`/`參數`/`適用情境`/`無`/`可選`/`必填`），且由 `test_foundation_and_markdown.py` L839–L841 顯式斷言 | 屬 Python 程式碼產出之單一表頭字面值，其餘 72/73 份物化 Skill 檔案皆已為 0 中文殘留；不影響任何編譯、門禁、測試或模型執行準確度 | **已透過 `aw.revision@en_workflows_catalog#01` 修復驗證完成** |

---

## 2. 詳細紀錄 (Detailed Entries)

### DI-01：`eval_macro_workflows_catalog` 表頭中文字面值殘留

- **背景事實**：`sub_03` 全倉終驗收掃描 73 份物化於 `.agents/skills/**/*.md` 的英文資產時，72/73 份為 100% 純英文（0 中文殘留）；唯一含少數中文詞的檔案是 `plan/references/workflow-catalog.md`，來源為 `yscb/source/agents-workflow/agents_workflow/builtins_macros.py` L1119–L1135 內 `eval_macro_workflows_catalog()` 動態產生的表格標題與欄值（`標準工作流`、`獨立步階`、`參數`、`適用情境`、`無`、`可選`、`必填`），同時 `yscb/source/agents-workflow/tests/test_foundation_and_markdown.py` L839–L841 對應斷言了這批中文字串。
- **影響評估**：不影響功能與測試（`aw compile`、`dev test` 全綠），但若希望全倉 73/73 份純 Agent 閱讀檔達到 100% 英文一致，僅需改動約 15 行 Python + 3 行測試斷言並重裝 `agents-workflow@build`。
- **候選處置**：
  1. **追加修復（推薦）**：簽核後追加一筆 `aw.revision` 將表頭改為英文（`Standard Workflows` / `Standalone Steps` / `Param` / `When to Use` / `None` / `optional` / `required`），同步測試與熱部署 `aw release`。
  2. **維持現狀 / 記入 TODO**：維持現行輸出不更動既有測試斷言。
