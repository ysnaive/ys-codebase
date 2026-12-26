@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)
# 效能閉環前置自檢與策略契約 (`code.perf-preflight`)

本手冊定義 `code.perf-loop` 首步 `code.perf-preflight` 之三項專案前置自檢、三軸探索與審計策略矩陣、雙出口不變性紅線、長任務暫態目標錨定與開發者啟動簽核門禁。

```markdown
code.perf-preflight 執行檢核表：
- [ ] 1. 實機執行並查驗 §1 三項專案前置自檢（測試防護網、可重現剖析／量測能力、Git 隔離與乾淨工作樹）
- [ ] 2. 依 perf_charter.tmpl.md 建立 perf_charter.md，向開發者呈遞 §2 三軸策略選項、測試口徑與長任務暫態錨定方案並鎖定
- [ ] 3. 與開發者對齊 §3 停止條件（至少勾選一項）及 KEEP/REVERT 保留門檻，保留 §4 未勾選 - [ ]
- [ ] 4. 執行 @{task}("agents-workflow.plan_check") 確認停駐 WAITING_APPROVAL，呈遞自檢與策略摘要卡後立即 End Turn
```

## 1. 三項專案前置自檢硬門禁 (Pre-Flight Readiness Audit)

進入多輪自治優化前，**嚴禁憑口頭印象跳過實測**，必須透過 `@{locale}("agent_tool.run_command")` 與 @{skill}("manual-ast")@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)／@{skill}("standards-testing")@{if.end}() 逐項取證並寫入 `perf_charter.md`（範本 `@{path}("aw.template://perf_charter.tmpl.md")`）：

1. **測試防護網完備**：確認目標模組具備可重複執行之自動化回歸測試集，實機跑通並記錄指令、案例總數與 100% 通過率；若缺乏核心行為回歸測試保護，**不得啟動閉環**。
2. **可重現效能分析與量測能力**：確認存在低雜訊、可重現之剖析器（Profiler）或基準量測流程，明確建置組態、預熱與多輪中位數統計口徑（索引／掃描類指標須同步記錄 `item_count` 吞吐量）；僅憑主觀體感或單次抖動數據不得過關。
3. **Git 隔離與乾淨工作樹**：確認基準分支工作樹乾淨（`git status --short` 無未提交異動），並約定將切出之獨立實驗分支名稱，確保任意輪次皆可零污染 `REVERT`。

## 2. 三軸策略選項矩陣、不變性紅線與暫態錨定

開跑前必先將以下策略選項呈遞給開發者評估拍板，並明確寫入 `perf_charter.md` `§2`：

| 策略維度 | 可選方案 | 適用情境與選用原則 |
| :--- | :--- | :--- |
| **探索策略** | **`profiling-hotspot`**（既有 Profiling 抓熱點）<br>**`module-deep-audit`**（錨定特定模組深度審計）<br>**`repo-wave-audit`**（全倉分 Wave 審計） | 明確延遲／吞吐目標選 `profiling-hotspot`；單一核心子系統深挖選 `module-deep-audit`；封版前全面體檢或長任務（如 `/goal`）選 `repo-wave-audit`。 |
| **探路工具模式** *(防探索閉路)* | **`ast-kdb-fast`**（預設：`ast`/`kdb` 批次快搜與圖譜定位）<br>**`no-ast-kdb`**（**禁用 `ast` 與 `kdb`**，目錄列舉＋原生讀檔／單檔搜尋裸讀）<br>**`hybrid-cross-check`**（快搜為主，@{if.begin}(config="agents-workflow-coding:subagents", value="off")收斂前或關鍵分片改採裸讀抽檢@{if.else}()指定 1 路抽檢或收斂前改採裸讀反查@{if.end}()） | **防範工具自指閉路與檢索盲區**：當優化對象本身為 `ast`/`kdb`/索引核心，或須排查漏索引與跨檔隱性結構時，建議啟用 `no-ast-kdb` 或 `hybrid-cross-check`，@{if.begin}(config="agents-workflow-coding:subagents", value="off")並嚴格遵守裸讀探路紀律@{if.else}()並將禁用約束直接寫入探路 Prompt@{if.end}()。 |
| **審計維度與測試口徑** | **① 效能優化**（必選）＋可複選：**② Profiling 埋點完善**、**③ BUG 修復**、**④ 程式碼潔淨度**<br>測試口徑：**`tests-readonly`**（純效能預設）vs. **`tests-strengthen-only`**（開 BUG／埋點時須顯式授權：允許新增測試／放嚴斷言，嚴禁放寬或刪除既有有效斷言） | **Profiling 埋點完善**僅針對實測排查暴露之高耗時黑盒瓶頸補齊關閉態零開銷之細粒度 Span（禁熱迴圈盲插樁），併入效能審計軸兼查不額外膨脹節點。 |
| **執行架構** | **`single-loop`**（輕量單點單熱點迴圈）<br>@{if.begin}(config="agents-workflow-coding:subagents", value="auto")**`wave-subagent`**（多波次五拍 Wave：剖析 → 1～3 路平行盲眼子代理探路 → 獨立盲眼反方假陽性反詰 → 主代理落地 → 波後遙測；見 `@{path}("aw.standard://BlindSubagentStandards.md")`）@{if.elif}(config="agents-workflow-coding:subagents", value="manual")**`wave-inline`** / 按需 **`wave-subagent`**（Wave 預設主代理分軸循序內聯探路與反詰自審；僅開發者顯式指定或呼叫 @{skill}("blind-subagent") 時委派盲眼子代理探路與反方複審）@{if.else}()**`wave-inline`**（純主視窗五拍 Wave：剖析 → 主代理分波分軸循序探路 → 內聯反詰自檢清單濾除假陽性 → 落地 → 波後遙測）@{if.end}() | 短時單點微調選 `single-loop`；中長任務或多維審計優先選多波次 Wave 架構。 |

- **雙出口不變性底線**：全程維持外部業務行為與 Public API 簽名契約不變、既有有效測試斷言零放寬。合規內部加速與零開銷剖析埋點走 **Exit A**；凡觸及語意契約、公開介面或須放寬測試者，一律零改碼轉記 `deferred_audit.md`（**Exit B**）。
- **長任務暫態目標錨定（選配，建議時間上限 $\ge 2$ 小時、多 Wave 或搭配 `/goal` 啟用）**：授權於切出隔離分支後，將 $\le 15$ 行高密度任務目標與硬禁令寫入宿主入口檔（如 `AGENTS.md`）受託管標記 `<!-- === YSCB_AGENTS END === -->` **之後**的 `<!-- === YSCB_TEMP_LOOP_GOAL BEGIN/END === -->` 區段（嚴禁修改託管區塊內部），避免多次 `/compact` 後遺忘策略與停機條件，並於 `code.perf-review` 強制移除。
- **四項可組合停止條件（§3 至少勾選一項）**：時間上限、輪次上限、連續收斂停機（連續 N 輪／波無收益）、目標達標停機。
- **`gate_perf_preflight` 硬規則**：
  - 任一前置自檢未通過或未勾選滿 3 項時，即便勾選 `[授權啟動]` 亦必回傳 `FAIL`（禁帶病強行啟動）。
  - `§3` 未勾選任何停止條件回傳 `FAIL`。
  - `§1` 全過且 `§3` 已定、但 `§4` 均未勾選時，停駐 `IN_PROGRESS`（`WAITING_APPROVAL`）靜待開發者拍板。
  - 開發者選勾 `[自檢未過／中止]` 或同時勾選兩項時回傳 `FAIL`；僅於開發者授權勾選 `[授權啟動]` 後放行進入 `code.perf-run`。

@{slot}("CODE_PERF_LOOP_GUIDES")

## 3. 前置自檢回報卡（強制 End Turn）

```markdown
### 🚦 code.perf-preflight 自檢與策略契約備妥（待開發者啟動簽核）
- **產出文件**：`plans/{plan_name}/perf_charter.md`（帳本：`plan.md`；§4 待簽核）
- **前置自檢**：測試防護網 `[通過/未過]` / 可重現量測 `[通過/未過]` / Git 乾淨工作樹 `[通過/未過]`
- **策略與契約**：探索=`[profiling-hotspot|module-deep-audit|repo-wave-audit]`｜工具=`[ast-kdb-fast|no-ast-kdb|hybrid]`｜維度=`[效能/埋點/BUG/潔淨]`｜架構=`[@{if.begin}(config="agents-workflow-coding:subagents", value="auto")wave-subagent|single-loop@{if.elif}(config="agents-workflow-coding:subagents", value="manual")wave-inline|wave-subagent|single-loop@{if.else}()wave-inline|single-loop@{if.end}()]`｜暫態錨定=`[啟用/停用]`｜停止條件=`[已勾選條件]`
- **待確認事項**：請確認契約與策略選項，是否授權勾選 `[授權啟動]` 進入 `code.perf-run` 閉環實驗，或選 `[自檢未過／中止]`？
```
@{if.end}()
