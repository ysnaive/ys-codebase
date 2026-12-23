@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)
# 不變性效能閉環自治實驗契約 (`code.perf-run`)

本手冊定義 `code.perf-loop` 核心自治階段 `code.perf-run` 之獨立分支初始化、Step 0 基線盤點、單熱點證據驅動實驗迴圈、Exit B 即時分流與 `gate_perf_run` 雙載體守門規則。

```markdown
code.perf-run 執行檢核表：
- [ ] 1. 自已簽核之 perf_charter.md 基準點切出隔離實驗分支，初始化 experiment_log.md 與 deferred_audit.md
- [ ] 2. 完成 Step 0 基線全量量測與熱點剖析排序，寫入 experiment_log.md §0
- [ ] 3. 逐輪迴圈：查停機條件 → 鎖定單一熱點假設 → 判定 Exit A/B → 實作與回歸／多輪中位數量測 → KEEP(1 commit) 或 REVERT(保留日誌)
- [ ] 4. 觸發契約停機條件後填寫 §3 停機原因與收官宣告，執行 @{task}("agents-workflow.plan_check") 推進至 code.perf-review
```

## 1. 雙載體初始化與 Step 0 基線盤點

- **雙強制載體**：
  - `experiment_log.md`（範本 `@{path}("template://perf_experiment_log.tmpl.md")`）：記錄 Step 0 基線、總表、逐輪剖析數據與最終停機宣告。
  - `deferred_audit.md`（範本 `@{path}("template://perf_deferred_audit.tmpl.md")`）：記錄所有 Exit B 候選項目；若全程無項目亦須建立並明載「無待審計項目」。
- **獨立分支與 Step 0**：
  1. 確認工作樹乾淨後切出 `perf_charter.md` 約定之隔離分支（嚴禁於主開發分支直接試錯）。
  2. 以契約約定組態執行基線基準測試（多輪取中位數）與熱點剖析，將基準 Commit、量測口徑與 Top 熱點排序寫入 `experiment_log.md` `§0`。

## 2. 單輪閉環實驗紀律 (Per-Iteration Discipline)

每一輪迭代嚴格遵循以下八步，並全程遵守 `@{path}("standard://CodeQualityStandards.md")` 與 @{skill}("manual-ast")@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)／@{skill}("standards-testing")@{if.end}()：

1. **停機條件前置檢查**：開輪前先核對 `perf_charter.md` `§3` 所有已勾選之停止條件（時間／輪次／連續收斂／目標達標）；任一觸發即停止開新輪並填寫 `§3` 收官宣告。
2. **鎖定單一聚焦假設**：僅針對剖析數據證實之單一熱點提出單變因假設，嚴禁單輪同時疊加多個無關改動導致歸因失真。
3. **不變性紅線預檢與 Exit B 即時分流**：動刀前檢視符號契約與呼叫端影響面；若該優化須更動底層業務邏輯、語意契約、Public API 或既有測試斷言，**立即停止改碼（Exit B）**，登記事實與預估收益至 `deferred_audit.md` 後切往下一個熱點。
4. **合規實作（Exit A）**：僅於目標模組內部撰寫語意等價之優化實作，或建立可於正式量測關閉之零開銷 Profiling Scope 以深化細粒度剖析；嚴禁修改 `tests/` 與任何敷衍修補（禁吞錯、禁降精度換假速度）。
5. **回歸守門實測**：透過 `@{locale}("agent_tool.run_command")` 跑過完整或受影響子系統自動化回歸測試，要求 100% 通過；任何既有測試失敗視為破不變性，直接進入 `REVERT` 或觸發 @{skill}("discuss") 排查。
6. **多輪中位數基準量測**：於相同建置組態、預熱與統計口徑下收集多輪量測中位數，與最新基線客觀對比。
7. **KEEP / REVERT 原子落帳**：
   - **KEEP**：回歸 100% 通過且達契約保留門檻 $\to$ 僅提交該輪代碼為 1 個獨立原子 Commit，記錄 Commit SHA 與數據至 `experiment_log.md` `§1`/`§2`。
   - **REVERT**：未達門檻、收益落於雜訊內或複雜度不成比例 $\to$ 完整還原工作樹代碼異動（不殘留實驗垃圾），**保留 `experiment_log.md` 失敗紀錄與洞察**，避免後輪重複踩坑。
8. **長程巡航與交接相容**：本階段完整相容 @{skill}("auto")、宿主 IDE 長任務模式（如 `/goal`），以及 @{skill}("pause") + @{skill}("continue") 跨對話斷點接續；實驗尚未收官時 `§3` 保持待收官態，由 `gate_perf_run` 回傳 `IN_PROGRESS`。

## 3. `gate_perf_run` 雙載體守門規則

- `experiment_log.md` 與 `deferred_audit.md` 必須**成對存在**（缺任一即 `FAIL`）。
- `experiment_log.md` 必須具備非空 `§0` 基線、`§1` 至少一筆 `KEEP`/`REVERT` 紀錄（或明載全數 Exit B 收斂），以及具體非佔位之 `§3` 停機原因宣告。
- 當 `§0`/`§1` 完備但 `§3` 尚為空白或 `Pending`/`TBD`/待收官佔位時，守門回傳 `IN_PROGRESS` 表示閉環仍在進行中；填妥具體停機原因後執行 `@{task}("agents-workflow.plan_check")` 即過站進入 `code.perf-review`。

@{slot}("CODE_PERF_LOOP_GUIDES")
@{if.end}()
