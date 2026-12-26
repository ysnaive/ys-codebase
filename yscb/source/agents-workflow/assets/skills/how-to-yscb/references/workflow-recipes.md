# YSCB 2.0 工作流心法與實戰食譜 (Workflow Recipes)

本手冊供 @{skill}("how-to-yscb") 於解答**角度 A（前 5 分鐘開局）**、**角度 B（工作流選型）**與**角度 D（進階組合拳）**時按需載入。

---

## 1. 核心哲學與前 5 分鐘開局（角度 A）

- **三大設計哲學**：
  1. **SSOT 檔案唯一真理**：規格與進度帳本（`plan.md`）落檔於 `@{path}("aw.plans://")`@{if.begin}(module="knowledge-db")，系統知識庫落檔於 `@{path}("kdb.docs://")`@{if.end}()，跨視窗零失憶。
  2. **極簡對話節流**：日常實戰僅呈遞精簡狀態卡，把上下文留給推理與交付。
  3. **零臆測與根因導向**：以 `Plan × Step × Workflow` 單一前沿狀態機推進，邊界未明先釐清，遇錯先查根因，過站以 `@{task}("agents-workflow.plan_check")` 機器守門。
- **前 5 分鐘標準開局**：
  1. **首次接入或換機**：執行 @{skill}("how-to-config-yscb") 完成專案角色邊界、個人宿主目標（`release_targets`）與模組組態健檢。
  2. **每日新開實戰視窗**：第一動輸入 @{skill}("context-init")，秒級載入專案準則、CLI 守門與活躍計畫大綱。

---

## 2. YSCB 2.0 `Plan × Step × Workflow` 選型矩陣（角度 B）

| 任務意圖與規模 | 推薦機制 / 節點 | 觸發入口或指令 | 核心產物與推進節奏 |
| :--- | :--- | :--- | :--- |
| **順手排程多件零足跡待處理小事** | **零足跡佇列 (`queue`)** | @{skill}("queue") | 透過 `@{task}("agents-workflow.queue_list")` 等子命令管理免建檔輕量任務佇列 |
| **隨手記一筆微觀技術債 / 小點子** | **輕量待辦 (`todo`)** | @{skill}("todo") | 免讀盲寫追加至 `TODO.md`（單調遞增 `TODO-XX`），可日後 `todo promote`（CLI 傳入 `aw.todo@TODO-XX`，帳本記為 `aw.todo#TODO-XX`） |
| **長期跨領域構想 / 儲備晉升** | **技術路線圖 (`roadmap`)** | @{skill}("roadmap") | 存於 `@{path}("aw.roadmap://")` 之 `{topic}.md`，成熟後物理搬移晉升立項 |
| **需求對齊或異常深度歸因** | **雙模決策討論 (`aw.discuss`)** | @{skill}("discuss") / @{skill}("plan") | 產出 `discuss_*.md` 鎖定 `DR-01..NN` 與顯式排除邊界後再推進 |
| **邊界明確之單步局部修訂或小實驗** | **受控快速修訂 (`aw.revision`)** | @{skill}("plan") / `@{task}("agents-workflow.plan_new") <slug> -s aw.revision` | 於 `revision_log.md` 紀錄動機、異動與驗證，單步過站 |
| **跨領域深度調研、方案剖析或多面向審計** | **三步調研 (`aw.research`)** | @{skill}("workflow-research") / `@{task}("agents-workflow.plan_new") <slug> -s aw.research@<topic>` | 零生產異動產出 3 節自由正文 `R{NN}_{topic}.md`（`frame -> analyze -> conclude`），廣域盤點、深度實證剖析與反詰後收斂詢問後續動作 |
| **大型多階段任務拆解** | **兩層子計畫 (`aw.sub-plan`)** | @{skill}("plan")（CLI 傳 `aw.sub-plan@<slug>`，帳本記為 `aw.sub-plan@<slug>#<NN>`） | 父計畫 `plan.md` 排入子計畫步階，子計畫 `sub_<NN>_<slug>/plan.md` 各自獨立推進至 `CLOSED` |
| **3～10+ 項批次子計畫藍圖與連續巡航** | **批次計畫流 (`aw.batch`)** | @{skill}("workflow-batch") / `@{task}("agents-workflow.plan_new") <slug> -s aw.batch` | 以 `aw.batch-plan` 簽核藍圖與豁免授權、動態插隊多個 `aw.sub-plan` 連續推進，並以 `aw.batch-review` 統一收斂結案 |
| **領域完整交付與結案歸檔** | **領域 Workflow + `aw.close`** | @{skill}("plan") → 確認後 @{skill}("auto") → `aw.close` | 依專案已安裝領域模組串接標準步階，全步階完工進入 `IDLE` 後掛入 `aw.close` 宣告 `CLOSED` |

> 可執行 `@{task}("agents-workflow.workflow_list")` 與 `@{task}("agents-workflow.workflow_show", detail="usage")` 即時查詢當前專案已註冊之全部通用與領域工作流及自動織入 `Wire`。

---

## 3. 進階組合拳與客製化擴充（角度 D）

1. **立項到連續巡航（@{skill}("plan") → @{skill}("auto")）**：先完成 `aw.discuss` 需求對齊與拍板，再顯式啟動 @{skill}("auto") 沿時間軸及 `aw.sub-plan` 連續推進並以 `@{task}("agents-workflow.plan_check")` 逐站把關，遇阻塞或 `[WAITING_APPROVAL]` 人工門禁即自動硬停。
2. **跨視窗省 Token 接力（@{skill}("pause") → 新視窗 @{skill}("continue")）**：對話變長時輸入 @{skill}("pause") 凍結現場至 `handoff.md`（狀態 `PAUSED`）；開啟新視窗輸入 @{skill}("continue") 自動恢復斷點並閱後即焚清除快照。
3. **遇阻熔斷與盲眼審查（@{skill}("discuss") & @{skill}("blind-subagent")）**：連試 2 次未過或觸及跨界修改立即觸發 @{skill}("discuss") 模式 B 歸因；需切斷主視窗偏見做冷眼審查或反方辯護時召喚 @{skill}("blind-subagent")。
4. **多宿主同步與專案擴充（目標同步 / @{skill}("skill-creator") / @{skill}("skill-audit")）**：透過 `@{task}("agents-workflow.target_add")` / `@{task}("agents-workflow.target_remove")` / `@{task}("agents-workflow.target_set")` 與 `@{task}("agents-workflow.release_cmd")` 同步多 IDE/CLI；用 @{skill}("skill-creator") 新增專案技能與插槽片段，用 @{skill}("skill-audit") 執行技能多維度體檢審計。
