@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)
# 軟體研發探索與子代理委派補充指引 (Exploration & Delegation)

本手冊僅於 `agents-workflow-coding:subagents` 非 `"off"` 時物化生效；當設定為 `"off"` 時由編譯器自動剔除不落盤（而 @{skill}("blind-subagent") 仍常駐可供人工顯式呼叫）。

## 1. 組態模式與啟動判準

- **`subagents: "auto"`**：跨模組、新建模組或全新功能於 `code.p04`、`code.p05`、`code.p06`（及條件式 `code.p07`）自動依下方門檻調度子代理。
- **`subagents: "manual"`**：所有階段預設由主代理內聯執行；僅於開發者顯式要求或高風險跨模組節點按需調用 @{skill}("blind-subagent") 或實作子代理。
- **正交範圍門檻（禁止硬編碼 LOC／檔案數常數）**：
  - **主代理內聯預設**：明確之局部 Bug 修復、或收斂於單一模組／單一類別群組同一職責軸線之變更，由主代理直接內聯審查與實作，保護 Token 預算。
  - **建議委派時機**：① 全新功能（`Feature`）或新建獨立模組／組件、② 橫跨多個模組或多個獨立類別（Classes）產生職責正交之結構性影響範圍、③ 跨子系統複雜缺陷需無錨定獨立歸因。

## 2. 軟體研發三大委派原型

所有盲眼審查與平行實作均須遵循 `@{path}("aw.standard://BlindSubagentStandards.md")` 與 `@{path}("aw.standard://SubagentStandards.md")`（單回合平行派發上限 **3~4 個**）：

| 適用階段 | 委派原型 | 權限與隔離契約 | 回傳與收斂要求 |
| :--- | :--- | :--- | :--- |
| **`code.p04` / @{skill}("auto")** | **動刀前憲法盲審**<br>*(Pre-Code Analyze)* | **純唯讀＋零錨定**：僅傳遞計畫目錄與規範路徑，不劇透主視窗設計理由；禁改檔、禁跑測。 | 核查 `DR-XX` 與排除邊界零漏接、既有組件查重、`CodeQualityStandards.md` 紅線；無硬傷直回 `REVIEW_STATUS: PASSED`。 |
| **`code.p05` / @{skill}("auto")** | **正交知情實作拆派**<br>*(Orthogonal Impl)* | **專屬寫檔所有權**：僅於契約已定稿且檔案邊界無重疊時派發；實作子代理禁各自跑全倉耗時測試或搶共用鎖。 | 完成指派模組源碼與單元測試，若涉及跨模組符號異動附帶變更座標清單，交主代理統一整合與回歸。 |
| **`code.p06` / 條件 `code.p07`** | **支柱三冷眼盲審**<br>*(Fresh-Eyes Review)* | **純唯讀＋禁實機跑測**：不提供實作敘述，僅提供計畫目錄，由子代理以唯讀工具與 `git status --short` / `git diff HEAD` 靜態檢視。 | 僅回報三類硬缺失（敷衍修補／測試鐵律／品質紅線、`P01`/`P03` 遺漏、Docstring 缺口）；禁報主觀命名微調；通過回 `REVIEW_STATUS: PASSED`。 |

## 3. 防錨定與節流收斂紀律

1. **禁止洩漏主視窗結論**：派發盲審或盲眼排錯子代理時，嚴禁附帶「我覺得問題在 X」或「為了 Y 才這樣寫」等誘導語句，避免錨定偏見。
2. **控制回條體積**：子代理回報以檔案路徑、行號座標與條列硬缺失為限，嚴禁在回報中傾倒整份原始碼或長篇日誌。
3. **主代理終審責任**：子代理完成修改或審查後，最終跨模組整合、全量回歸驗證與 `@{task}("agents-workflow.plan_check")` 過站一律由主代理統一把關。
@{if.end}()
