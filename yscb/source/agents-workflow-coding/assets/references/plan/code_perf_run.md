@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)
# 不變性效能閉環自治實驗契約 (`code.perf-run`)

本手冊定義 `code.perf-loop` 核心自治階段 `code.perf-run` 之獨立分支初始化、長任務暫態目標錨定、Step 0 基線盤點、雙模式實驗迴圈（@{if.begin}(config="agents-workflow-coding:subagents", value="auto")`wave-subagent` / `single-loop`@{if.elif}(config="agents-workflow-coding:subagents", value="manual")`wave-inline` / 按需 `wave-subagent` / `single-loop`@{if.else}()`wave-inline` / `single-loop`@{if.end}()）、Exit B 即時分流與 `gate_perf_run` 雙載體守門規則。

```markdown
code.perf-run 執行檢核表：
- [ ] 1. 自已簽核之 perf_charter.md 基準點切出隔離實驗分支，初始化 experiment_log.md 與 deferred_audit.md（長任務依契約寫入暫態目標錨點）
- [ ] 2. 完成 Step 0 基線全量量測（含 item_count 吞吐計數）與熱點剖析排序，寫入 experiment_log.md §0
- [ ] 3. 依契約模式（五拍 Wave 閉環或 single-loop 單點迴圈）自治推進：查停機 → 探路與假陽性反詰 → Exit A/B 分流 → 實作回歸遙測 → KEEP(1 commit) 或 REVERT(保留日誌)
- [ ] 4. 觸發契約停機條件後填寫 §3 停機原因與收官宣告，執行 @{task}("agents-workflow.plan_check") 推進至 code.perf-review
```

## 1. 雙載體初始化、暫態目標錨定與 Step 0 基線

- **雙強制載體**：
  - `experiment_log.md`（範本 `@{path}("aw.template://perf_experiment_log.tmpl.md")`）：記錄 Step 0 基線、總表、逐輪／逐波剖析數據與最終停機宣告。
  - `deferred_audit.md`（範本 `@{path}("aw.template://perf_deferred_audit.tmpl.md")`）：記錄所有 Exit B 候選項目；若全程無項目亦須建立並明載「無待審計項目」。
- **獨立分支與長任務暫態目標錨定**：
  1. 確認工作樹乾淨後切出 `perf_charter.md` 約定之隔離分支（嚴禁於主開發分支直接試錯）。
  2. 若契約啟用「長任務暫態目標錨定」，於切出隔離分支後，在宿主入口檔（如 `AGENTS.md`）之 `<!-- === YSCB_AGENTS END === -->` **之後**（未啟用託管標記者附於文末；**嚴禁修改受託管區塊內部**）追加 $\le 15$ 行獨立暫態區塊，作為跨 `/compact` 防遺忘錨點：
     ```markdown
     <!-- === YSCB_TEMP_LOOP_GOAL BEGIN === -->
     ## [TEMP] 長任務閉環目標錨點（code.perf-review 收尾必刪）
     - **計畫與分支**：`plans/<plan>/`｜隔離分支 `<branch>`
     - **策略鎖定**：探索=`<strategy>`｜工具=`<retrieval_mode>`｜維度=`<axes>`｜架構=`<execution_mode>`
     - **硬禁令與停機**：<特殊禁令如禁用 ast/kdb、測試口徑、單波回歸範圍>；停機條件=<已勾選項>
     <!-- === YSCB_TEMP_LOOP_GOAL END === -->
     ```
- **Step 0 基線盤點**：以契約約定組態執行基線基準測試（多輪取中位數，索引／掃描類指標必伴隨 `item_count` 如 `indexed_files`/`checked_docs` 防工作集漂移）與熱點剖析，寫入 `experiment_log.md` `§0`。

## 2. 雙模式閉環執行紀律

全程遵守 `@{path}("aw.standard://CodeQualityStandards.md")` 與 @{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)@{skill}("standards-testing")@{if.end}()；工具呼叫嚴格遵循契約鎖定之探路工具模式（選 `ast-kdb-fast` 時搭配 @{skill}("manual-ast")；選 `no-ast-kdb` 時**嚴禁呼叫 `ast`/`kdb` 相關工具**，改以目錄列舉與原生讀檔逐檔探索）。

@{if.begin}(config="agents-workflow-coding:subagents", value="auto")
### 2.1 多波次 Wave 閉環協定（`wave-subagent` 模式，推薦用於中長任務）

每個 Wave 固定執行五拍，並依 `@{path}("aw.standard://BlindSubagentStandards.md")` 維持唯讀盲審與零預設偏見：

1. **Wave 基線遙測與停機預檢**：核對 `perf_charter.md` `§3` 所有停止條件；以最新波後數據作為本波基線（首波即 Step 0）。
2. **盲眼子代理平行探路（1～3 路）**：
   - 依契約勾選維度派發獨立唯讀盲眼子代理（上限 3 路：① **效能＋Profiling 埋點完善**、② **BUG 修復**、③ **程式碼潔淨度**），餵入本波剖析基線、已收錄 Exit B 清單與已排除項避免重複回報。
   - **探路策略與防閉路執行**：依 `profiling-hotspot`（沿火焰圖熱點下鑽）／`module-deep-audit`（鎖定模組全檔深挖）／`repo-wave-audit`（全倉分片掃描）下達範圍；若採 `no-ast-kdb` 或 `hybrid-cross-check` 抽檢路，必於子代理 Prompt 明令禁用 `ast`/`kdb` 改走目錄枚舉＋原生讀檔。
   - **收斂軸動態縮編**：若任一審計軸已**連續 2 波回報 0 筆有效發現**，後續 Wave 自動停派該軸，集中預算於仍有產出之軸向。
3. **獨立盲眼假陽性反詰（Devil's Advocate）**：將本波全數候選發現彙整交由**獨立盲眼反方子代理**複審，逐項查驗是否為真熱點／真缺陷、是否違反不變性須轉 Exit B、或存在隱性副作用（如全域停用 GC、破壞鎖序、吞錯等），先剔除假陽性再交主代理落刀。
4. **逐項實證落地、雙出口分流與原子提交**：
   - 主代理逐項核實源碼與影響面：觸及業務語意、Public API 或須放寬既測者立即 **Exit B** 零改碼登記 `deferred_audit.md`；合規者走 **Exit A** 實作並跑靶向回歸，達門檻即單筆原子 Commit（`KEEP`），未達標或回歸失敗則完整還原代碼並於 `experiment_log.md` 留存失敗洞察（`REVERT`）。
   - **Profiling 埋點完善專屬紀律**：僅針對本波剖析實測暴露之高耗時黑盒階段補齊關閉態零開銷 Span（禁對熱迴圈逐次呼叫盲插樁）；其 `KEEP` 門檻為 **「補出可觀測子階段＋非剖析基準無退化＋回歸 100% 通過」**，日誌類型標註 `Profiling`。
5. **波後遙測與分層回歸守門**：跑波後多輪中位數剖析（直接作為下波基線）＋受影響模組 Logical 回歸；**凡本波異動核心底座（啟動器、Daemon、Watcher、IPC、鎖或部署器），當波強制補跑對應靶向 E2E 測試**，避免邊界缺陷累積至總收尾。
@{if.elif}(config="agents-workflow-coding:subagents", value="manual")
### 2.1 多波次 Wave 閉環協定（預設內聯 `wave-inline`／按需委派 `wave-subagent`）

每個 Wave 固定執行五拍；**預設由主代理分軸循序內聯探路與反詰自審**，僅於開發者顯式指定或呼叫 @{skill}("blind-subagent") 時，改以 1～3 路唯讀盲眼子代理平行探路＋獨立盲眼反方子代理假陽性反詰（見 `@{path}("aw.standard://BlindSubagentStandards.md")`）：

1. **Wave 基線遙測與停機預檢**：核對 `perf_charter.md` `§3` 所有停止條件；以最新波後數據作為本波基線（首波即 Step 0）。
2. **分軸探路（1～3 軸）**：
   - 依契約勾選維度逐軸盤點（① **效能＋Profiling 埋點完善**、② **BUG 修復**、③ **程式碼潔淨度**），對照本波剖析基線、既有 Exit B 清單與已排除項避免重複掃描。
   - **探路策略與防閉路執行**：依 `profiling-hotspot`／`module-deep-audit`／`repo-wave-audit` 鎖定範圍；選 `no-ast-kdb` 或 `hybrid-cross-check` 抽檢時禁用 `ast`/`kdb` 改走目錄枚舉＋原生讀檔。
   - **收斂軸動態縮編**：若任一審計軸連續 2 波 0 筆有效發現，後續 Wave 自動跳過該軸。
3. **假陽性反詰複審**：在改碼前逐項執行內聯反詰自審（若獲指定則委派獨立盲眼反方子代理），核驗是否為真熱點／真缺陷、是否違反不變性須轉 Exit B、或存在隱性副作用（全域停用 GC、破壞鎖序、吞錯等），先剔除假陽性再動手。
4. **逐項實證落地、雙出口分流與原子提交**：觸及語意／API／放寬測試者零改碼登錄 `deferred_audit.md`（Exit B）；合規項逐筆實作、靶向回歸並原子 Commit（`KEEP`）或還原保留洞察（`REVERT`）。**Profiling 埋點完善**僅針對實測高耗時黑盒補零開銷 Span，專屬 `KEEP` 門檻為「補出可觀測子階段＋非剖析無退化＋回歸 100% 通過」。
5. **波後遙測與分層回歸守門**：跑波後多輪中位數剖析（兼任下波基線）＋受影響模組 Logical 回歸；凡異動核心底座（啟動器、Daemon、Watcher、IPC、鎖或部署器），當波強制補跑對應靶向 E2E。
@{if.else}()
### 2.1 多波次純主視窗 Wave 閉環協定（`wave-inline` 模式，推薦用於中長任務）

每個 Wave 於主視窗固定執行五拍：

1. **Wave 基線遙測與停機預檢**：核對 `perf_charter.md` `§3` 所有停止條件；以最新波後數據作為本波基線（首波即 Step 0）。
2. **分軸循序探路（1～3 軸）**：
   - 主代理依契約勾選維度分軸循序掃描（① **效能＋Profiling 埋點完善**、② **BUG 修復**、③ **程式碼潔淨度**），對照本波剖析基線、已收錄 Exit B 清單與已排除項避免重複盤點。
   - **探路策略與防閉路執行**：依 `profiling-hotspot`（沿火焰圖熱點下鑽）／`module-deep-audit`（鎖定模組全檔深挖）／`repo-wave-audit`（全倉分片掃描）鎖定範圍；若採 `no-ast-kdb` 或 `hybrid-cross-check` 抽檢，嚴格禁用 `ast`/`kdb` 改走目錄枚舉＋原生讀檔。
   - **收斂軸動態縮編**：若任一審計軸已**連續 2 波回報 0 筆有效發現**，後續 Wave 自動跳過該軸，集中預算於仍有產出之軸向。
3. **內聯假陽性反詰自檢清單**：動手改碼前，由主代理對本波全部候選發現逐項執行反方自檢（① 是否具備實測熱點或規格書證據、② 是否觸及外部語意／Public API／測試斷言而應轉 Exit B、③ 是否具隱性副作用如全域停用 GC、破壞鎖序、吞錯或微觀過優化），先剔除假陽性再落地。
4. **逐項實證落地、雙出口分流與原子提交**：
   - 觸及業務語意、Public API 或須放寬既測者立即 **Exit B** 零改碼登記 `deferred_audit.md`；合規者走 **Exit A** 實作並跑靶向回歸，達門檻即單筆原子 Commit（`KEEP`），未達標或回歸失敗則完整還原代碼並於 `experiment_log.md` 留存失敗洞察（`REVERT`）。
   - **Profiling 埋點完善專屬紀律**：僅針對本波剖析實測暴露之高耗時黑盒階段補齊關閉態零開銷 Span（禁對熱迴圈逐次呼叫盲插樁）；其 `KEEP` 門檻為 **「補出可觀測子階段＋非剖析基準無退化＋回歸 100% 通過」**，日誌類型標註 `Profiling`。
5. **波後遙測與分層回歸守門**：跑波後多輪中位數剖析（直接作為下波基線）＋受影響模組 Logical 回歸；**凡本波異動核心底座（啟動器、Daemon、Watcher、IPC、鎖或部署器），當波強制補跑對應靶向 E2E 測試**，避免邊界缺陷累積至總收尾。
@{if.end}()

### 2.2 輕量單點迴圈（`single-loop` 模式）

1. **停機預檢 → 鎖定單一剖析熱點假設 → Exit A/B 預檢**（觸及契約即零改碼寫入 `deferred_audit.md`）。
2. **合規實作（Exit A / 零開銷 Profiling 埋點）→ 回歸 100% 通過 → 多輪中位數量測 → `KEEP`（1 原子 Commit）或 `REVERT`（還原代碼、保留日誌洞察）**。
3. 本階段完整相容 @{skill}("auto")、宿主 IDE 長任務模式（如 `/goal`），以及 @{skill}("pause") + @{skill}("continue") 跨對話斷點接續。

## 3. `gate_perf_run` 雙載體守門規則

- `experiment_log.md` 與 `deferred_audit.md` 必須**成對存在**（缺任一即 `FAIL`）。
- `experiment_log.md` 必須具備非空 `§0` 基線、`§1` 至少一筆 `KEEP`/`REVERT` 紀錄（或明載全數 Exit B 收斂），以及具體非佔位之 `§3` 停機原因宣告。
- 當 `§0`/`§1` 完備但 `§3` 尚為空白或 `Pending`/`TBD`/待收官佔位時，守門回傳 `IN_PROGRESS` 表示閉環仍在進行中；填妥具體停機原因後執行 `@{task}("agents-workflow.plan_check")` 即過站進入 `code.perf-review`。

@{slot}("CODE_PERF_LOOP_GUIDES")
@{if.end}()
