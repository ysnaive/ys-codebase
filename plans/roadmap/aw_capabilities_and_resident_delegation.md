# 長期路線圖技術儲備提案 (Roadmap Proposal)

> **提案主題**：`aw-capabilities-and-resident-delegation` — 本機宿主環境能力體系、`/how-to-config-yscb` 自檢閉環與主從常駐委派執行模式  
> **建立日期**：2027-01-02  
> **儲備狀態**：Proposed  
> **目標範疇**：`agents-workflow`（本機環境能力組態、父子能力依賴防呆、條件編譯剪枝、`doctor` 自檢診斷、`/how-to-config-yscb` 自動探測流程與主從常駐委派 Overlay Skill）及下游擴充模組（如 `agents-workflow-coding`）  
> **前置解鎖條件**：全倉 `Mode A` 批次重構結案；且正式晉升立項後首步**必須先透過 `aw.discuss` 完成「父子能力依賴防呆機制」與「常駐子代理輪替／熔斷協定」之深度設計拍板**後始得動工  

> **路線圖流轉提示**：本檔存放於 `plans/roadmap/aw_capabilities_and_resident_delegation.md`；待前置條件成熟時，執行 `python yscb.py aw roadmap promote aw_capabilities_and_resident_delegation` 將提案晉升為正式開發計畫。

---

## 1. 願景與解決痛點 (Vision & Motivation)

- **核心痛點與動機**：
  1. **環境能力層級倒掛與無差別物化**：現行子代理開關僅置於下游 `agents-workflow-coding`，基底 `agents-workflow` 缺乏統一的本機環境能力模型，導致關閉子代理時仍照常物化 `SubagentStandards.md`、`BlindSubagentStandards.md` 與 `/blind-subagent`；同時同一宿主 Target 下不同使用者之真實環境（配額限制、無狀態沙盒／容器、可用工具原語與個人偏好）差異極大，無法靠靜態 Target 預設值精準裁剪技能集。
  2. **高頻迭代下的主從職責與上下文壽命缺口**：現行子代理規範預設每次派發均為 `0 Context` 一次性無狀態任務（局部微調強制主代理 Inline 親自讀改碼與跑測試），導致高頻迭代約十餘輪即塞滿主代理上下文並觸發壓縮，沖淡架構討論脈絡；若借用 `/swarm` 替代，則引入多節點共享看板與監控之額外協作開銷。
- **長期願景與目標定位**：
  1. 於基底 `agents-workflow` 建立與 `TargetSpec` 解耦之**本機顯式環境能力體系（路線 B：以 `config.local` 為單一真源）**，結合 `doctor` 未自檢提醒與 `/how-to-config-yscb`「會話工具自省自動探測 + 單卡批次確認」閉環，按本機真實環境精準剪枝並物化最適技能與守則。
  2. 於有效能力 `resident_subagents` 開啟時，解鎖物化**正交「主從常駐委派執行模式 Overlay Skill」**（不綁死特定工作流，可自由疊加於日常對話微調、`aw.revision`、`code.iterate`、`code.full`），令主代理專職架構討論、派發與帳本門禁（目標支撐約 ~100 個小 case 始需壓縮），常駐子代理則透過會話續傳原語保溫半成品與已讀原始碼上下文專職落地實作。
- **範疇與邊界約束**：
  - **涵蓋範疇**：基底 7 項純能力開關（`subagents`、`resident_subagents`、`subagent_model_selection`、`native_swarm`、`parallel_tool_calls`、`daemon_mode`、`structured_ask`）加 `probed` 自檢標記、原 `agents-workflow-coding` 子代理開關上提收斂、父子能力依賴防呆機制、`/how-to-config-yscb` 自檢擴充，以及主從常駐委派 Overlay Skill。
  - **明確排除**：不在組態中記錄具體模型名稱字串（模型世代演進極快，僅保留純布林 `subagent_model_selection` 能力開關以避免組態腐化），亦不在 `TargetSpec` 硬編碼宿主環境能力假設。

---

## 2. 前置依賴與啟動成熟度條件 (Prerequisites & Readiness)

- **前置解鎖條件與觸發時機**：
  1. 現行全倉 `Mode A` 批次重構計畫（含 `agents-workflow` 與 `agents-workflow-coding` 領域中立性收斂）交付穩定。
  2. **【強制前置討論門檻】立項後必須先設計再動工**：執行 `roadmap promote` 立項後，首步**必須先掛載 `aw.discuss`**，針對下方父子能力依賴防呆模型與常駐委派邊界完成多方案推演與 `DR-XX` 拍板，嚴禁跳過設計討論直接改碼。
- **成熟度就緒判準（動工前必先討論完善之核心設計議題）**：
  1. **【首要必議】父子能力依賴之防呆機制與語意模型**：子代理能力階梯（父開關 `subagents` 與衍生子能力 `resident_subagents`、`subagent_model_selection` 等）及未來跨模組能力樹具有明確父子相依性，動工前須先討論定案：
     - 父開關關閉（如 `subagents == "off"`）而子項設定仍為 `true` 時，應採「宣告式父子依賴關係 + 編譯期／`@{if}` 求值層自動連帶壓制有效值（Effective Coercion，支援一鍵總開關切換且保留子項原設定）」、「`config set`／`aw compile` 顯式衝突阻斷或結構化警告」，或兩者分層結合；
     - `doctor`／組態檢視如何清晰區分呈現「儲存原值（Configured）」與「連帶生效值（Effective）」，並確保各 Skill 模板作者無須手動重複撰寫多層巢狀 `@{if}` 即能 100% 防止孤兒段落誤物化。
  2. **主從常駐委派之會話輪替與熔斷邊界**：界定常駐子代理累積多輪後的熱上下文輪替時機、跨無關模組切換時的輕量交接摘要契約，以及子代理阻斷／配額耗盡時的回報與接手協議。
  3. **下游模組領域能力自檢匯聚方式**：確認下游擴充模組（如軟體測試框架開關或視覺驗收能力）如何與基底能力表在 `/how-to-config-yscb` 單卡自檢中統一呈現與寫入。

---

## 3. 初步方案輪廓與風險備忘 (Initial Sketch & Risks)

- **核心設計不變量 (Core Invariants)**：
  1. **本機真源隔離（`config.local`）與 `TargetSpec` 職責純淨**：`TargetSpec` 僅定義路徑與方言詞彙；環境能力一律存放於個人本地層，不汙染團隊共用 `config.project.json`。
  2. **出廠保守零幻覺預設與 `doctor` 非侵入引導**：未自檢前（`probed = false`）採最小安全預設集（`subagents = "off"` 等），確保未知代理環境絕不物化不存在之工具指令，並由 `doctor` 提示執行 `/how-to-config-yscb` 解鎖。
  3. **單一防呆真源與空檔徹底剪枝**：父子能力依賴必須在引擎／組態解析層統一把關，關閉之能力所屬標準檔、技能目錄與內嵌段落經條件編譯與 Liveness 收摺後徹底不落盤且零斷裂引用。
  4. **主代理百輪免壓縮紀律**：主從常駐委派 Overlay 啟用時，主代理嚴守討論、增量指針派發與門禁把關職責，禁止直接陷入源碼讀改與測試日誌迴圈。
- **概念機制與階段演進構想**：
  - **Phase A（`aw.discuss` 架構拍板 $\to$ 基底能力引擎與父子防呆落地）**：先完成父子依賴防呆設計討論，再實作 `agents-workflow` 能力組態、有效能力解析、`doctor` 未自檢診斷，並上提收斂原 `agents-workflow-coding` 子代理開關與全套標準／技能剪枝條件。
  - **Phase B（`/how-to-config-yscb` 自動自省探測與單卡確認閉環）**：擴充環境自檢步驟，由當前會話 Agent 自省可用工具原語與實測 Daemon 模式，單卡確認後寫入 `config.local` 並執行 `aw compile` 與 `aw release`。
  - **Phase C（正交主從常駐委派 Overlay Skill 落地）**：實作受 `resident_subagents` 有效能力閘門控制之主從高頻委派技能，打通保溫子代理續傳、輕量回執與非對稱模型協作體驗。
  - **主要風險備忘**：若父子能力依賴未在引擎層收斂為單一有效值解析機制，後續新增技能或下游模組極易因漏寫父級條件而在 `subagents = "off"` 時殘留半截子代理指引；故必須嚴守「先於 `aw.discuss` 把父子防呆語意設計透徹再動工」之門檻。
