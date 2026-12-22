# YSCB 2.0 工作流心法與實戰食譜 (Workflow Recipes)

本手冊供 @{skill}("how-to-yscb") 於解答**角度 A（前 5 分鐘開局）**、**角度 B（工作流選型）**與**角度 D（進階組合拳）**時按需載入。

---

## 1. 核心哲學與前 5 分鐘開局（角度 A）

- **三大設計哲學**：
  1. **SSOT 檔案唯一真理**：規格、進度帳本（`changelog.md`）與知識庫皆落檔於 `@{path}("workflow.plans://")` 與 `@{path}("workflow.docs://")`，跨視窗零失憶。
  2. **極簡對話節流**：日常實戰僅呈遞精簡狀態卡，把上下文留給推理與編碼。
  3. **零臆測與根因導向**：邊界未明先釐清，遇錯先查根因，過站以 `@{task}("agents-workflow.plan_check")` 機器守門。
- **前 5 分鐘標準開局**：
  1. **首次接入或換機**：執行 @{skill}("how-to-config-yscb") 完成專案角色邊界、個人宿主目標（`release_targets`）與模組組態健檢。
  2. **每日新開實戰視窗**：第一動輸入 @{skill}("context-init")，秒級載入專案準則、CLI 守門與活躍計畫大綱。

---

## 2. YSCB 2.0 工作流選型矩陣（角度 B）

| 任務意圖與規模 | 推薦機制 / 工作流 | 觸發入口或指令 | 核心產物與推進節奏 |
| :--- | :--- | :--- | :--- |
| **順手排程多件零足跡待處理小事** | **零足跡佇列 (`queue`)** | @{skill}("queue") | 透過 `@{task}("agents-workflow.queue_list")` 等子命令管理免建檔輕量任務佇列 |
| **隨手記一筆微觀技術債 / 小點子** | **輕量待辦 (`todo`)** | @{skill}("todo") | 免讀盲寫追加至 `TODO.md`（單調遞增 `TODO-XX`），可日後打包立項 |
| **長期跨模組構想 / 儲備晉升** | **技術路線圖 (`roadmap`)** | @{skill}("roadmap") | 存於 `@{path}("workflow.roadmap://")` 之 `{topic}.md`，成熟後一鍵晉升立項 |
| **邊界明確之單步局部修訂** | **快速修訂 (`aw.revision`)** | @{skill}("new-plan") / `@{task}("agents-workflow.plan_new") <slug> -s aw.revision` | 於 `revision_log.md` 紀錄動機、異動與驗證，單步過站 |
| **需求對齊或異常深度歸因** | **決策討論 (`aw.discuss`)** | @{skill}("discuss") / `@{task}("agents-workflow.plan_new") <slug> -s aw.discuss` | 產出 `discuss_*.md` 鎖定 `DR-01..NN` 決策後再推進 |
| **大型跨階段史詩藍圖** | **母傘主計畫 (`Umbrella`)** | @{skill}("new-plan")（建立母傘 + `sub_XX` 子計畫） | 以 `umbrella_overview.md` 統籌兩層子計畫滾動交付 |
| **完整領域開發交付（如 `code.full`）** | **領域複合流 + 自動推進** | @{skill}("new-plan") → 確認後 @{skill}("auto") | 依已安裝領域模組（如 `code.full`）串接規格、實作與測試守門，搭配 @{skill}("auto") 連續推進 |
| **高複雜度技術選型與方案權衡** | **五步深度調研 (`aw.research`)** | @{skill}("research") | 產出 `R{NN}_{topic}.md`，經取證與反方拷問後於三出口（升級實施／轉 Roadmap／歸檔）拍板 |

> 可執行 `@{task}("agents-workflow.workflow_list")` 即時查詢當前專案已註冊之全部通用與領域工作流節點。

---

## 3. 進階組合拳與客製化擴充（角度 D）

1. **立項到連續交付（@{skill}("new-plan") → @{skill}("auto")）**：先完成 `aw.discuss` 需求對齊與拍板，再顯式啟動 @{skill}("auto") 連續推進多個步階並以 `@{task}("agents-workflow.plan_check")` 逐站把關，遇阻塞或需人工驗收即自動停手。
2. **跨視窗省 Token 接力（@{skill}("pause") → 新視窗 @{skill}("continue")）**：對話變長時輸入 @{skill}("pause") 凍結現場至 `handoff.md`；開啟新視窗輸入 @{skill}("continue") 自動恢復斷點並原子清理交接快照。
3. **遇阻熔斷與盲眼審查（@{skill}("discuss") & @{skill}("blind-subagent")）**：連修 2 次未過或觸及跨界修改立即觸發 @{skill}("discuss") 歸因；需切斷主視窗偏見做冷眼審查或反方辯護時召喚 @{skill}("blind-subagent")。
4. **多宿主同步與專案擴充（目標同步 / @{skill}("skill-creator") / @{skill}("skill-optimizer")）**：透過 `@{task}("agents-workflow.target_add")` / `@{task}("agents-workflow.target_remove")` / `@{task}("agents-workflow.target_set")` 與 `@{task}("agents-workflow.release_cmd")` 同步多 IDE/CLI；用 @{skill}("skill-creator") 新增專案技能與插槽片段，用 @{skill}("skill-optimizer") 瘦身與優化既有技能。
