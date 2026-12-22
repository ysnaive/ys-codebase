# 通用五步深度調研手冊 (`aw.research`)

本手冊定義 `aw.research` 五步認知骨架（對應 `R{NN}_{topic}.md` `§1` ~ `§5`，範本 `@{path}("template://RXX_research_report.tmpl.md")`）、證據導向紀律、盲眼探索協定與三出口裁決卡片格式。

## 1. 五步調研執行檢核與節點契約

每完成一個章節可即時執行 `@{task}("agents-workflow.plan_check")` 驗證合規並貪婪推進帳本；全五步皆共用同一份 `R{NN}_{topic}.md`（由 `aw.research_frame` 自動初始化）：

1. **`aw.research_frame`（`§1` 命題拆解與評估判準）**：
   - 鎖定核心問題、硬性限制條件、明確非目標範圍（Out-of-Scope）與客觀評估指標（效能、複雜度、維護成本、風險等）。
2. **`aw.research_evidence`（`§2` 現況基線與事實取證）**：
   - 收集第一手客觀現況、實測基線、文獻／規範事實與邊界數據；**嚴禁在此步預先下結論或帶入偏好立場**。
   - **支柱一盲眼探索**：當調研橫跨多模組、多領域或海量文檔，或需去錨定客觀盤點時，依 `@{path}("standard://BlindSubagentStandards.md")` 與 @{skill}("blind-subagent") 派發唯讀盲眼子代理獨立取證（無子代理環境則降級為本體客觀核實）。
@{slot}("RESEARCH_EVIDENCE_GUIDES")
3. **`aw.research_analyze`（`§3` 核心剖析與候選方案權衡）**：
   - 嚴格對照 `§1` 評估判準橫向對比具代表性方案之優缺點、資源代價與相容性。
   - **反陪跑原則 (`No Strawman Alternatives`)**：僅比較真實可行且具差異化之方案，**嚴禁為填表而虛構毫無競爭力的假陪跑方案**；若命題屬純機制剖析或量化調查，聚焦深度證據與歸納即可。
4. **`aw.research_challenge`（`§4` 反方壓力測試與風險邊界）**：
   - 切換至反方辯護視角（建議結合 @{skill}("blind-subagent") 執行 Devil's Advocate 獨立審查），主動尋找推薦方案的極端失效邊界、隱性維護成本、翻盤閾值與對應緩解措施。
5. **`aw.research_conclude`（`§5` 結論收斂與出口裁決）**：
   - 收斂唯一首選結論與客觀取捨摘要，擬定三出口流轉建議；**先保留 `§5` 核取方塊為 `- [ ]`**，執行 `@{task}("agents-workflow.plan_check")` 確認停駐於 `[WAITING_APPROVAL]` 後，呈遞下方三出口裁決卡並 **End Turn 等待開發者拍板**。

## 2. 極簡三出口裁決卡（強制 End Turn）

```markdown
### [RESEARCH] R{NN}_{topic} 調研結論與出口裁決
- **產出文件**：`R{NN}_{topic}.md`、`changelog.md`
- **調研命題**：[1 行核心問題]
- **核心結論**：[1~2 行首選建議、關鍵證據與主要翻盤風險]
- **三出口建議**：
  1. **出口 ① 升級實施**：於同計畫 `@{task}("agents-workflow.plan_add") <工作流>` 原地銜接，或轉交 @{skill}("new-plan")
  2. **出口 ② 長期儲備**：轉入 @{skill}("roadmap") 儲備藍圖，或以 @{skill}("todo") 登記微觀待辦
  3. **出口 ③ 放棄歸檔**：記錄放棄理由，簽核後執行 `@{task}("agents-workflow.plan_archive")` 歸檔
- **待確認事項**：請問是否採納上述結論並裁定採取哪一出口？
```

## 3. 拍板簽核與過站閉環

開發者選定出口後，將結論與選定出口補記於 `R{NN}_{topic}.md` `§5`，勾選確認項 `- [x]`，並執行 `@{task}("agents-workflow.plan_check")` 完成 `aw.research_conclude` 過關，再依所選出口執行流轉。
