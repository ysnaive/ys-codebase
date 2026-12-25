# `agents-workflow` (`aw 2.0`) — 新版 Plan 機制架構、使用者端視角與註冊者端視角規格書

> **所屬模組**：`module:agents-workflow` (`aw 2.0`, Tier 0 純標準庫代碼微內核模組［無自身 `pip_dependencies`，安裝期硬依賴 `ast >= 2.0.0.0` L0 唯讀解析］，短別名 `aw`)
> **核心依賴**：`core >= 2.0.0.0`、`ast >= 2.0.0.0`（直接復用內建 `language="markdown"` 調用 L0 唯讀 `ast.parse_files` / `ast.query_regions` 執行 Markdown CST 無損結構定位；原位位元組替換由 `agents-workflow` 內部私有工具 `_byte_patch.apply_byte_edits` 執行）
> **關聯領域能力包**：`agents-workflow-coding`（軟體研發節點與驗證門禁包）、`knowledge-db`（文檔與知識庫橫切門禁包）及專案級 `config://agents-workflow/contribute.json`
> **狀態**：`v3.4 定案版 — 第零公理 + 三鉤子 (prepare/gates/on_resume) 全 @task 委派 + Composite@{param} 參數廣播鎖定 + 純四態產物簽核門禁 + plan override 二元 (--skip|--truncate) + 完整 SDK/Event DTO`

## 1. 新版 Plan 核心機制與內核架構 (Core Mechanism & Kernel Architecture)

### 1.1 第一性原理定位與第零公理 (`Plan ⟺ Directory + changelog.md`)

在人類與無狀態 AI Agent 協作的工程環境中，一般 `SKILL.md` 屬於「無狀態、單次載入 Context、純靠模型軟性自律」的短程程序；一旦任務跨越數十輪工具呼叫、多檔案修改或觸發上下文壓縮（Context Compaction），模型極易發生規則衰減（漏步驟、跳過邊界檢查、遺忘文檔或測試同步）。

`aw 2.0` 的 **Plan（計畫）** 機制正是為了解決長時程高合規執行而設計的「可被 CLI 強行守門的有狀態巨型 SKILL」（Macro-Skill Runtime & Gate Engine），並建立在兩條極簡微內核公理之上：

- **第零公理（唯一結構不變量）**：**「一個計畫實例 $\iff$ 一個計畫資料夾 + 一份 `changelog.md` 主控帳本」**。除了這兩者之外，內核對資料夾內應該有哪些檔案、檔案長什麼結構、走什麼階段或包含哪些附屬資產保持 **100% 零硬編碼預設**。計畫資料夾底下的任何子目錄，**唯若且唯若該子目錄自身包含 `changelog.md`** 時，才被內核識別為動態子計畫（`sub_XX/`，嚴守最大深度 $\le 2$ 層，禁止三層嵌套）；不含 `changelog.md` 的子目錄（如實測數據 `bench_raw/`）與自由伴隨檔案皆自然共存。
- **三鉤子全 `@task` 委派原則（零內核領域魔法、零 JSON 驗證 DSL）**：`aw` 內核專司「DAG 拓撲攤平、`changelog.md` 外框狀態機、本機焦點快取與下一關指引投影」，**不解析參數語意、不自建流水號模板、不代建模板檔案、不發明任何 JSON 條件驗證語法，亦不硬編碼帳本列後方的敘述與檔名**；功能節點的「掛載初始化與參數產出（`prepare`）」、「過站檢核（`gates`）」與「斷點消費接續（`on_resume`）」**100% 委派予下游標準 `Core 2.0` `@task` 執行**。

```mermaid
flowchart LR
    A["功能節點池 (actions)"] --> C["子圖攤平器 + {id}@{param} 切分"]
    B["複合接線板 (composites)"] --> C
    C -->|"plan new / add / insert"| P["掛載鉤子 prepare @task"]
    P -->|"resolved_param + 初始 summary/files + 建鷹架"| D["唯一結構不變量 (目錄 + changelog.md)"]
    D -->|"plan check"| G["檢核鉤子 gates @task"]
    G -->|"四態裁決 + 更新 summary/files"| D
    D -->|"plan resume"| R["接續鉤子 on_resume @task"]
    R -->|"閱後即焚 + 更新 summary/files"| D
```

### 1.2 「功能節點 (`actions`)」、「複合節點 (`composites`)」與 `{id}@{param}` 參數化實例協議

`aw 2.0` 統一以兩種正交節點組裝任意規模的工作流，並全系統統一採用連續字串 **`{識別唯一 id}@{自帶附加參數}`**（對齊 `systemd` `unit@instance` 實例化慣例）支援單一功能節點的多實例複用與參數透傳：

1. **功能節點（`ActionNodeSpec` — 僅 6 個零魔法欄位的純靜態宣告）**：
   - 全系統真正執行工作與驗收的原子單元（如 `aw.discuss`、`aw.revision`、`aw.handoff`、`aw.todo`、`aw.research_frame`～`aw.research_conclude`、`code.P01`～`code.P07`、`code.r_verify_api`、`code.r_impact`、`kdb.docs`）。
   - 僅包含四組純靜態資訊：① 預設標題（`title`）、② 前置輸入知識（`refs: skills + docs`）、③ 預期交付產物與模板靜態提示（`outputs`，純供指引展示與下游 Task 讀取，零驗證語法）、④ 三階段生命週期鉤子（`prepare / gates / on_resume`；人工簽核與批次預授權一律透過產物顯式確認項驅動 `gates` 回傳 `IN_PROGRESS` 或 `PASS`，內核零死常數布林鎖）。**自身不攜帶任何 `after / before` 順序邊，亦不預設插入位置**。
   - 單點定義、全系統零複製共用；且**單一功能節點本身即可直接作為 1 節點微型工作流獨立運行**。
2. **複合節點（`CompositeNodeSpec` — 純具名聚合容器）與頂層正交接線（`wires: tuple[WireSpec, ...]`）**：
   - `composites` 僅宣告 `title`、`summary` 與 `chain`（順序串聯之功能節點或子複合節點），不夾帶 `after / before` 接線。
   - 頂層獨立擴充點 **`wires`** 專責宣告正交的拓撲依附規則 `{ node, after, before, scope }`：`scope: ["*"]`（預設）為**全域必跑依附**（凡任何複合流或單步 `plan add/insert` 觸發錨點節點皆自動連帶展平，如 `kdb.docs_sync` 自動前置於 `code.P07`）；`scope: ["code.research", ...]` 則為**受限複合流範圍**（僅於指定複合流展開時生效，目標複合流或錨點未安裝時自動靜默略過、絕不生出孤兒空殼）。單步節點與複合流程共用同一套 `compile_dag` 攤平內核。
3. **步階參數化實例協議（全系統統一連續 `{action_id}@{param}` — 內核切分、Task 產出與驗收）**：
   - **全介面 1:1 同構、跨 Shell 免引號安全與 `Composite@{param}` 參數向下廣播**：無論在 `contribute.json`、`changelog.md` §1 或 CLI 指令中，步階實例一律寫為單一連續識別符 `{node_id}` 或 `{node_id}@{param}`（以**第一個 `@`** 切分；註冊於 `actions` 與 `composites` 之基礎鍵名禁止含 `@`；`param` 為不含空白、換行與反引號之單行非空字串）。當對複合節點傳入 `{composite_id}@{outer_param}`（如 `code.research@ipc_overhead`）時，攤平器自動將 `@{outer_param}` 向下廣播予展開鏈中**尚未綁定硬編碼 `@inner_param` 之葉功能節點**（已自帶如 `ops.send_wave@tw` 者維持其自有參數），原生支援同一計畫內多主題複合流程重複實例化。詞中 `@` 在 Bash、Zsh（含 `EXTENDED_GLOB`）、PowerShell 與 `cmd.exe` 皆 100% 原生免引號直通，亦與 Markdown `#` 標題零語法衝突。
   - **參數補全、流水號配號與複合廣播鎖定**：內核不內建任何 `init` 或 `{seq}` 規則；當節點於 `new / add / insert` 誕生時，內核將使用者輸入的 `raw_param`（未帶 `@` 為 `None`）與帳本快照交給該節點的 `prepare` `@task`，由其決定最終 `resolved_param`（如補 `"init"`、掃描帳本遞增 `"01"` 或 `"REV-02"`、或對缺參當場回傳 `issues` 攔截）。但**當外層以 `Composite@{param}` 廣播非空參數時，各葉節點 `prepare` 僅能檢核合法性、禁止靜默改寫已廣播之 `param`**，確保同複合實例之兄弟節點以一致鍵值查閱 `ledger_steps`。
   - **帳本全案唯一實例鍵**：決定 `resolved_param` 後，完整字串 `{action_id}@{resolved_param}`（若 `resolved_param` 為 `None` 則為 `{action_id}`）即成為 `changelog.md` §1 的全案唯一實例鍵（`instance_id`）；`plan add` / `plan insert` 若與 `§1` 既有實例鍵撞名直接拒絕報錯（且 `list_item` CST 解析器負責解讀 `[/]` 與 `[-]` 狀態框）。每一列維持 `[ ] → [/] → [x]` 單調收斂。

### 1.3 唯一狀態控制面：`changelog.md` 外框語法與下游 Task 動態敘述協議

- **全系統模板統一採用 `*.tmpl.md` 副檔名**：如 `discuss.tmpl.md`、`RXX_research_report.tmpl.md`、`handoff.tmpl.md`、`revision_log.tmpl.md`、`P01_requirements_spec.tmpl.md`、`PXX-YY_auto.tmpl.md`，使 IDE 搜檔與知識庫索引永遠不會混淆「含佔位符模板」與「真實產物」。
- **內容檔全面廢除可變狀態標頭**：所有計畫內容檔頂部僅保留建檔時**一次寫死、永不再改**的不可變元資料（名稱、建立日期、建立模型），並固定附帶靜態相對連結 `> 狀態帳本：[changelog.md](./changelog.md)`。
- **`changelog.md` 三段式結構與外框／內容職責分工**：
  1. **頂部封套標頭**：記錄 `計畫名稱`、`建立日期`與 `所屬主計畫`（僅 `sub_XX` 子計畫具備）。
  2. **`§1 工作流步階清單 (Workflow Steps)`**：內核僅負責讀寫統一結構外框：
     `- [{state}] `{instance_id}` — {summary}`（若 `files` 非空則尾隨 `` (`{file_1}`, `{file_2}`) ``）。
     - **外框狀態（內核維護）**：`[ ]` 待辦、`[/]` 當前唯一活躍前沿、`[x]` 已過關、`[-]` 人類強制豁免。**內核嚴格維持「由上往下第一個未完成（非 `[x]` 且非 `[-]`）的節點恆標為唯一 `[/]`，其後方未完成節點恆為 `[ ]`」之單一前沿不變量**（若人類於編輯器將某上游列由 `[x]` 手改回 `[ ]`，下次執行指令時內核自動將其正規化為 `[/]`，並將排在其下方的舊 `[x]` 同步重置回 `[ ]` 待重驗）。
     - **列尾敘述與檔名（下游 `@task` 產出）**：`{summary}` 與 `{files}` 完全由該步階的 `prepare`、`gates` 或 `on_resume` `@task` 回傳決定（僅當節點未配置 `prepare` 或 Task 回傳 `summary=None` 時，內核才以靜態 `ActionNodeSpec.title` 兜底）；下次呼叫時內核透過 `markdown_cst` 無損解析回 `LedgerStepSnapshot(summary, files)` 供下游跨步查閱。
  3. **`§2 變更與過站紀錄 (Audit Log)`**：按時間倒序追加之不可變審計表格（`| 日期時間 | 動作 / 步階 | 模型 | 摘要 |`）。

### 1.4 顯式雙軌動態插點：`plan add`（尾端排隊）vs. `plan insert`（前沿搶佔熔斷）

所有動態動作（掛載完整工作流、中途熔斷討論、技術調研、中斷交接、待辦併入、事後修訂）皆收斂為對 `changelog.md` §1 的**兩種顯式位置操作**：

| 插點指令 | 帳本拓撲位置與前沿變化 | 典型應用場景 |
| :--- | :--- | :--- |
| **`plan add {id[@param]}`**（尾端排隊 Append） | 經各葉節點 `prepare` 初始化後，附加於 **`changelog.md` §1 最尾端**：(1) 若前方仍有進行中步階，原 `[/]` 完全不受打斷，新節點以 `[ ]` 排入隊尾作為結案前必驗屏障；(2) 若前方步階皆已 `[x]`，新加入的第一顆節點自動成為新前沿 `[/]`。 | (1) 開局討論定案後掛上領域主流程：`plan add code.full`；(2) 中途併入待辦防遺忘：`todo promote TODO-14` 自動執行 `plan add aw.todo@TODO-14`；(3) 單步快速迭代推進或結案後追加迭代：`plan add aw.revision`（`prepare` 自動配號 `aw.revision@REV-01`、`@REV-02` 並追加章節鷹架） |
| **`plan insert {id[@param]}`**（前沿搶佔 Preempt） | 經 `prepare` 初始化後，即時插入於**當前活躍前沿 `[/]` 正上方**：新插入節點立刻成為新的唯一活躍前沿 `[/]`，原前沿節點暫退為 `[ ]`（保留其既有 `summary` 與 `files`），強制先解決插入事項後才解鎖原步驟。 | (1) 實作中途撞上設計歧義緊急熔斷：`plan insert aw.discuss@wal_lock`；(2) 實作前或中途插入阻塞式專題調研：`plan insert code.research@sqlite_fts`（或通用 `aw.research@market_pricing`）；(3) 跨視窗中斷凍結交接：`plan insert aw.handoff`（`prepare` 自動配號 `aw.handoff@01` 並建 `handoff.md`；`plan check` 驗過結構後因具 `on_resume` 停駐於 `[/]` `(Paused)`，待新視窗 `plan resume` 呼叫 `on_resume` 閱後即焚並轉 `[x]`） |

### 1.5 三鉤子驅動之前沿貪婪推進、`plan override` 人類強制干預與容器正交機制

1. **三階段生命週期鉤子（`prepare` → `gates` → `on_resume`）**：
   - **`prepare`（選配，於 `new / add / insert` 呼叫）**：產出 `resolved_param`、建立初始檔案或追加章節鷹架，並回傳初始 `summary` 與 `files`（若 `issues` 非空則阻斷插入並印出 `Fix Hint`）。
   - **`gates`（於 `check / archive` 呼叫）**：回傳四態 `status`（`PASS | IN_PROGRESS | NOT_STARTED | FAIL`）與更新後之 `summary`、`files`、`issues`；多顆 `gates` 按嚴重度晶格 `FAIL > NOT_STARTED > IN_PROGRESS > PASS` 聚合。
   - **`on_resume`（選配，於 `plan resume` 呼叫）**：凡宣告 `on_resume` 的節點（如 `aw.handoff`），於 `plan check` 通過 `gates` 後保持停駐於 `[/]` `(Paused)`；直到呼叫 `plan resume` 時，內核執行 `on_resume` `@task`（由該 Task 自行讀取並刪除瞬態檔、回傳輸出文本與更新後的 `summary` / `files=()`），隨即將該節點標為 `[x]` 並解鎖下一關前沿。
2. **四行純狀態機貪婪推進（Greedy Frontier Cascade）與防偽重驗**：
   - `plan check` 先對所有既有 `[x]` 節點重新呼叫其 `gates` 執行**防偽重驗**（略過 `[-]` 節點；而已消費之 `aw.handoff` 由其自有 `check_handoff` 見帳本狀態為 `passed` 且無殘留未消費檔直接回傳 `PASS`），若回傳非 `PASS` 則立即將該節點降級退回為唯一前沿 `[/]`（其下方舊 `[x]` 同步退為 `[ ]`）並報錯阻斷。
   - 接著檢核當前唯一活躍前沿 $F_0$：若 $F_0$ 回傳 `FAIL` 或 `NOT_STARTED`，回傳 **`EXIT 1`** 並僅輸出 $F_0$ 的 `Fix Hint`；若 $F_0$ 回傳 `IN_PROGRESS`（例如任務尚有未勾選 `- [ ]` 或人工驗收／出口裁決欄尚待簽核），平穩保持於 $F_0$（**`EXIT 0`**）；若 $F_0$ 達 `PASS`（且無待消費之 `on_resume`），標為 `[x]` 並繼續往後探測：遇 `PASS` 連環打勾；遇 `NOT_STARTED`、`IN_PROGRESS` 或具待消費 `on_resume` 節點則**平穩停駐為新前沿 `[/]`（`EXIT 0`）**；遇 `FAIL` 先將已過關步階增量落盤為 `[x]`，停在違規節點 `[/]` 回傳 **`EXIT 1`**。
3. **單一 `GATED` 人工強制干預指令（`plan override` — 二元收斂：`--skip` 單步豁免與 `--truncate` 中斷截尾）**：
   - 所有人工覆寫與提前收攤統一收斂至 **`GATED` 等級**的 **`plan override`**（必填 `--skip | --truncate` 二選一 + 必填 `-m "<理由>"`，移除 `--pass` 以確保 `[x]` 100% 代表 gate 真實通過、絕不與防偽重驗衝突）：`--skip` 強制豁免單步為 `[-]`（防偽重驗自動跳過）；`--truncate` 直接截除當前與後方所有未執行的尾巴步階並記帳於 `§2`。
4. **零雙重帳本之動態 `sub_XX/` 聚合與單向事件（`EventBus`）**：
   - `sub_XX/` 子計畫不寫入母計畫 `changelog.md` §1，僅於開立時在母計畫 `§2` 留下一筆 `spawn` 紀錄，其即時進度與母計畫歸檔資格由 CLI 依第零公理掃描所有 `sub_*/changelog.md` 動態聚合；狀態躍遷後透過 `ctx.emit()` 廣播 `aw.step_passed`、`aw.plan_completed`、`aw.plan_archived`。

## 2. 使用者端視角 (Consumer Perspective — Agent & Human DX)

### 2.1 本機顯式焦點快取（`plan current` / `plan set-active`）— 100% 杜絕隱式觸發

`aw 2.0` 採用純本機焦點指標（`cache://agents-workflow/active_plan.json`，位於 `.cache/` 天然排除於 Git 與 Google Drive 同步之外）：

1. **零警告狀態查詢（`yscb aw plan current`）**：已綁定時印出當前活躍計畫相對路徑與前沿節點（`EXIT 0`）；**未綁定時直接輸出單字 `none`（同樣 `EXIT 0`，`--json` 回傳 `{"active_plan": null}`）**。
2. **嚴格兩階目標解析（零目錄盲猜）**：操作指令優先讀取單次顯式傳入的 `-p / --plan {plan}`（平行子代理專用，**不改寫**本機 `active_plan.json`）；未傳 `-p` 時嚴格只讀 `active_plan.json`。若快取為 `none`，一律拒絕隱式執行並列出可選計畫提示先 `set-active`。
3. **焦點自動綁定與自動清空閉環**：`plan new` 建立新計畫（或 `--parent` 建立 `sub_XX` 子計畫）時預設自動切換焦點至該新建計畫（加 `--no-active` 可抑制）；`plan archive {plan}` 強制必填目標名，歸檔完成後若該案（或其底下子計畫）為當前 `active` 則**自動重置為 `none`**。

### 2.2 四維度儲備與選配排程體系（日常直通為主、`queue` 按需選用）

日常開發 80% 維持「**直接立項（`plan new` 或 `roadmap / todo promote`）→ 處理 → 結案封存 → 評估下一項**」的最短路徑：

- **`roadmap`（長期無序方向池 `plans/roadmap/{topic}.md`）**：遠期跨模組抽象演進構想；`roadmap promote {topic}` 物理搬移為計畫目錄下之 `roadmap.md`。
- **`todo`（短期無序備忘匣 `plans/TODO.md`）**：開發途中免讀盲寫（`todo add`）之微觀技術債；`todo promote {ID...}` 可開新案，或併入既有計畫（寫入 `todo.md` 並自動 `plan add aw.todo@{ID}` 排入帳本尾端必驗）。
- **`queue`（選配短期有序接棒佇列 `plans/QUEUE.md`）**：**僅在已明確排定「做完本案緊接著要依序執行哪幾棒獨立任務」時按需使用**（空佇列時物理零檔案、零 CLI 提示噪音）。提供 `queue add "<標題>"`（排隊尾）、`queue insert "<標題>"`（插第一棒）與 `queue pop --slug {slug}`（取出隊首開新 `plan`，隊空自動刪檔）。

### 2.3 Plan 與儲備子系統 CLI 門面契約速查表

| CLI 指令 (`yscb aw ...`) | 安全分級 | 核心行為與焦點／帳本互動契約 |
| :--- | :---: | :--- |
| `plan`（或 `plan status [-p {plan}]`） | `SAFE` | 唯讀顯示全域活躍計畫與 `sub_XX` 即時聚合看板（以 `*` 標示本機 `active` 計畫）；帶 `-p` 顯示單案明細。 |
| `plan current [--json]` | `SAFE` | 唯讀查詢本機當前鎖定計畫；**無鎖定計畫時直接輸出 `none`（`EXIT 0`）**。 |
| `plan set-active {plan}` / `plan set-active --clear` | `SAFE` | 顯式切換本機 `cache://agents-workflow/active_plan.json` 焦點（支援主計畫或 `sub_XX` 唯一子字串），或清空為 `none`。 |
| `plan new {slug} [node[@param] ...] [--parent {plan}] [--no-active]` | `SAFE` | 建立計畫目錄（或 `sub_XX` 子目錄）與 `changelog.md`（未填 `node` 預設掛載 `aw.discuss`），預設自動設為 `active`。 |
| `plan add {node[@param] ...} [-p {plan}]` | `SAFE` | **尾端排隊**：經 `prepare` 初始化後將功能節點或攤平之複合節點附加至 `changelog.md` §1 尾端，不打斷當前進行中前沿。 |
| `plan insert {node[@param] ...} [-p {plan}]` | `SAFE` | **前沿搶佔**：經 `prepare` 初始化後將節點即時插入於當前活躍前沿 `[/]` 正上方（成為新 `[/]` 熔斷原流程）。 |
| `plan check [-p {plan}] [-m "<摘要>"]`（別名 `verify`） | `SAFE` | 前置防偽重驗 + `gates` 四態前沿貪婪推進（增量落盤）+ 更新帳本 `summary / files` + 投影下一關 `refs` 或 `Fix Hint`。 |
| `plan override (--skip\|--truncate) [-p {plan}] -m "<理由>"` | `GATED` | **人類強制干預**：`--skip` 強制豁免單步為 `[-]`（防偽重驗跳過）；`--truncate` 中斷截除當前與後方未執行尾段。 |
| `plan resume [-p {plan}]` | `SAFE` | 若前沿節點具 `on_resume` 則執行該 Task（如印出並刪除 `handoff.md`）後標 `[x]` 解鎖下一關；否則萃取確定性恢復膠囊。 |
| `plan archive {plan} [--force]` | `GATED` | 必填頂層 `{plan}`（支援頂層計畫唯一子字串匹配，歧義或指向 `sub_XX` 拒絕）；母計畫與全 `sub_XX` 終局重驗通過後移入 `workflow.archived://{YYYY}/{MM}/`（不檢查根目錄 `CHANGELOG.md`），並自動清空對應 `active` 快取。 |
| `plan search [query] [--dr] [--year] [--json]` | `SAFE` | 跨活躍與封存計畫檢索 `DR-XX` 決策紀錄或全文關鍵字。 |
| `todo [add\|list\|promote]` / `roadmap [list\|promote]` | `SAFE` | 儲備管理；`roadmap promote` 開新案預設掛載 `aw.discuss`；`todo promote --slug` 開新案預設掛載 `aw.discuss` + `aw.todo@{ID}`，不帶 `--slug` 則併入當前 `active`（或 `-p`）計畫隊尾。 |
| `queue [list\|add\|insert\|pop\|remove]` | `SAFE` | **選配**近期有序接棒佇列；`add` 排尾端、`insert` 插第一棒、`pop --slug {slug}` 取出隊首開立新 `plan`。 |
| `workflow [node_id]` | `SAFE` | 檢視已聚合之工作流／節點清單、攤平後拓撲、各步 `refs / outputs / prepare / gates / on_resume` 與 `ProvenanceGraph` 來源。 |

*(註：所有寫入 `changelog.md` §2 審計表的指令統一支援選配 `--model "<名稱>"`，未傳時讀取 `YSCB_AGENT_MODEL`，人類終端直敲預設記為 `Human`。)*

## 3. 註冊者端視角 (Registrar Perspective — Zero-Magic Schema & 3-Hook `@task` SDK)

### 3.1 Python 強型別擴充契約與三鉤子 `@task` 協定

`ActionNodeSpec`（6 欄位）與 `StepOutputSpec`（3 欄位）不含任何參數生成規則、建檔魔法、死常數人工鎖或驗證語法；所有動態行為均透過 `prepare`、`gates`、`on_resume` 三組強型別 `@task` 協定（由 `yscb.agents_workflow.sdk` 公開匯出）交由下游完整掌控：

```python
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Annotated, Literal, Optional

from core.surface.sdk import (
    ContribField,
    EventMetadata,
    ExtensionPointSpec,
    MergeStrategy,
    SemanticUri,
    TaskRef,
    define_event,
)
from core.surface.sdk.advanced import TaskId

GateVerdict = Literal["PASS", "IN_PROGRESS", "NOT_STARTED", "FAIL"]


@dataclass(frozen=True, slots=True)
class StepRefsSpec:
    """步階前置輸入知識：分離邏輯技能 ID（自動套用 skill_prefix 轉譯）與參考手冊 URI。"""

    skills: Annotated[tuple[str, ...], ContribField(merge=MergeStrategy.EXTEND)] = ()
    docs: Annotated[tuple[str, ...], ContribField(merge=MergeStrategy.EXTEND)] = ()


@dataclass(frozen=True, slots=True)
class StepOutputSpec:
    """純靜態產物與模板宣告（零建檔與驗證魔法；供 Next Step Lens 展示及下游通用 Task 讀取）。"""

    path: str
    template: Optional[str] = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class ActionNodeSpec:
    """功能節點：6 欄位純靜態能力宣告，參數生成、鷹架、四態檢核、帳本敘述與接續全委派予三鉤子 @task。"""

    title: str = ""
    refs: StepRefsSpec = field(default_factory=StepRefsSpec)
    outputs: Annotated[tuple[StepOutputSpec, ...], ContribField(merge=MergeStrategy.REPLACE)] = ()
    prepare: Optional[TaskId] = None
    gates: Annotated[tuple[TaskId, ...], ContribField(merge=MergeStrategy.EXTEND)] = ()
    on_resume: Optional[TaskId] = None


@dataclass(frozen=True, slots=True)
class WireSpec:
    """複合節點內部針對分支或外部插隊節點之局部拓撲接線。"""

    after: Annotated[tuple[str, ...], ContribField(merge=MergeStrategy.EXTEND)] = ()
    before: Annotated[tuple[str, ...], ContribField(merge=MergeStrategy.EXTEND)] = ()


@dataclass(frozen=True, slots=True)
class CompositeNodeSpec:
    """複合節點：純拓撲接線板，可串聯功能節點（含 @{param} 參數化實例）與子複合節點。"""

    title: str = ""
    summary: str = ""
    chain: Annotated[tuple[str, ...], ContribField(merge=MergeStrategy.EXTEND)] = ()
    wires: Annotated[Mapping[str, WireSpec], ContribField(merge=MergeStrategy.MERGE)] = field(
        default_factory=dict
    )


@dataclass(frozen=True, slots=True)
class LedgerStepSnapshot:
    """changelog.md §1 既有步階快照（summary 與 files 由前次 Task 產出並經 markdown_cst 無損讀回）。"""

    instance_id: str
    action_id: str
    param: Optional[str]
    state: Literal["pending", "active", "passed", "skipped"]
    summary: str = ""
    files: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PlanGateIssue:
    """單筆診斷問題與 Agent 自我修正指引（Fix Hint）。"""

    file: str
    category: str
    message: str
    fix_hint: str
    severity: Literal["FAIL", "WARN", "INFO"] = "FAIL"
    line: Optional[int] = None


@dataclass(frozen=True, slots=True)
class PlanPrepareRequest:
    """new / add / insert 掛載功能節點時傳入 prepare @task 之上下文。"""

    plan_dir: SemanticUri
    action_id: str
    raw_param: Optional[str]
    outputs: tuple[StepOutputSpec, ...]
    ledger_steps: tuple[LedgerStepSnapshot, ...]


@dataclass(frozen=True, slots=True)
class PlanPrepareResult:
    """prepare @task 回傳之最終實例參數、初始帳本敘述與預綁定檔名（issues 非空時直接阻斷插入）。"""

    resolved_param: Optional[str] = None
    summary: Optional[str] = None
    files: tuple[str, ...] = ()
    issues: tuple[PlanGateIssue, ...] = ()


@dataclass(frozen=True, slots=True)
class PlanGateRequest:
    """plan check / archive 檢核步階時傳入 gates @task 之唯讀上下文。"""

    plan_dir: SemanticUri
    instance_id: str
    action_id: str
    param: Optional[str]
    outputs: tuple[StepOutputSpec, ...]
    ledger_steps: tuple[LedgerStepSnapshot, ...]


@dataclass(frozen=True, slots=True)
class PlanGateResult:
    """gates @task 回傳之四態裁決、可選下游自由語意停靠標籤（status_label），以及最新敘述與綁定檔名。"""

    status: GateVerdict
    summary: Optional[str] = None
    files: tuple[str, ...] = ()
    issues: tuple[PlanGateIssue, ...] = ()
    status_label: Optional[str] = None


@dataclass(frozen=True, slots=True)
class PlanResumeRequest:
    """plan resume 命中前沿具 on_resume 鉤子之節點時傳入之上下文。"""

    plan_dir: SemanticUri
    instance_id: str
    action_id: str
    param: Optional[str]
    outputs: tuple[StepOutputSpec, ...]
    ledger_steps: tuple[LedgerStepSnapshot, ...]


@dataclass(frozen=True, slots=True)
class PlanResumeResult:
    """on_resume @task 執行完畢（如閱後即焚 handoff.md）後回傳之終端輸出與更新後帳本敘述／檔名。"""

    output_text: str = ""
    summary: Optional[str] = None
    files: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VerifyMarkdownInput:
    """AW_VERIFY_MARKDOWN_REF 請求 DTO：支援獨立檔全檢與 P{XX}-{YY}_auto.md 單一 H2 區段切檢。"""

    file_uri: SemanticUri
    template_uri: SemanticUri
    is_sub_plan: bool = False
    section_heading_prefix: Optional[str] = None
    check_portability: bool = True


@dataclass(frozen=True, slots=True)
class VerifyMarkdownOutput:
    """AW_VERIFY_MARKDOWN_REF 回傳 DTO：提供結構問題清單、全檔與分章節未勾選數及各 H2 正文。"""

    issues: tuple[PlanGateIssue, ...] = ()
    warnings: tuple[PlanGateIssue, ...] = ()
    unchecked_count: int = 0
    unchecked_by_section: Mapping[str, int] = field(default_factory=dict)
    section_bodies: Mapping[str, str] = field(default_factory=dict)


AW_VERIFY_MARKDOWN_REF: TaskRef[VerifyMarkdownInput, VerifyMarkdownOutput] = TaskRef(
    task_id=TaskId("agents-workflow.verify_markdown"),
    input_type=VerifyMarkdownInput,
    output_type=VerifyMarkdownOutput,
)


@dataclass(frozen=True, slots=True)
class AwStepPassedPayload:
    """aw.step_passed 單向事件載荷。"""

    plan_dir: str
    instance_id: str
    action_id: str
    files: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AwPlanCompletedPayload:
    """aw.plan_completed 單向事件載荷。"""

    plan_dir: str
    total_steps: int


@dataclass(frozen=True, slots=True)
class AwPlanArchivedPayload:
    """aw.plan_archived 單向事件載荷。"""

    plan_dir: str
    archived_dir: str


AW_STEP_PASSED_EVENT: EventMetadata[AwStepPassedPayload] = define_event(
    "aw.step_passed", AwStepPassedPayload
)
AW_PLAN_COMPLETED_EVENT: EventMetadata[AwPlanCompletedPayload] = define_event(
    "aw.plan_completed", AwPlanCompletedPayload
)
AW_PLAN_ARCHIVED_EVENT: EventMetadata[AwPlanArchivedPayload] = define_event(
    "aw.plan_archived", AwPlanArchivedPayload
)


AW_WORKFLOW_EXTENSION_POINTS: tuple[ExtensionPointSpec[object], ...] = (
    ExtensionPointSpec(
        name="actions",
        payload_type=dict[str, ActionNodeSpec],
        description="Reusable context-free functional step nodes.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="composites",
        payload_type=dict[str, CompositeNodeSpec],
        description="Composable workflow DAG wiring boards.",
        merge_strategy=MergeStrategy.MERGE,
    ),
)
```

### 3.2 `aw` 提供的兩項下游減負工具（兼顧 0-Python 組態與 Python 自由度）

1. **內建通用雙鉤子 `@task`（`agents-workflow.scaffold_outputs` + `agents-workflow.check_outputs`）**：專供「單檔 + 單 `*.tmpl.md` 模板 + 全檔待辦閉合」的標準節點（含下游專案 0 行 Python 的 `config/agents-workflow/contribute.json`）直接選配掛載：
   - `scaffold_outputs`（掛於 `prepare`）：若 `outputs[*].path` 含 `{param}` 且 `raw_param is None` 則回傳缺參 `Fix Hint`；否則將 `{param}` 代入檔名，於檔案尚不存在時由 `template` 渲染初始鷹架並回傳初始 `files`。
   - `check_outputs`（掛於 `gates`）：檢查目標檔案是否存在（`NOT_STARTED`）、標題與佔位符是否合規（`FAIL`）、待辦 `- [ ]` 是否全數閉合（`IN_PROGRESS` vs. `PASS`），通過時回傳 `files`。
2. **符合 `Dev 2.0` 跨模組隔離之 `yscb.agents_workflow.sdk` 檢核服務（`AW_VERIFY_MARKDOWN_REF`）與純零 I/O 輔助函式**：為嚴守 `CROSS_MODULE_SOURCE_IMPORT` 邊界，下游模組不直接匯入 `agents_workflow.*` 內部包，而是透過公開 `yscb.agents_workflow.sdk` 調用 `ctx.call(AW_VERIFY_MARKDOWN_REF, VerifyMarkdownInput(...))`（底層以 `ast` L0 唯讀座標檢核不可變標頭、殘留 HTML 註解、動態佔位符、防否定詞誤判之章節對齊與 `QUICK_PATCH` / `FULL_REWRITE` 分流提示及指定章節 `- [ ]` 待辦計數）與純標準庫 `extract_active_requirement_ids()`，並由 `agents-workflow` 內部私有 0-I/O `ByteEdit` / `apply_byte_edits` 執行帳本原位替換，讓下游領域模組以十餘行純 SDK Python 實作多形態 `P{XX}-{YY}_auto.md` 匹配與跨步對帳。

### 3.3 四種註冊角色實戰範例

#### 角色 A：`aw` 內建通用功能節點與 5 步調研骨架自我註冊（100% 零領域偏見）

```json
{
  "actions": {
    "aw.discuss": {
      "title": "目標對齊與決策討論",
      "refs": { "skills": ["discuss"], "docs": ["skill://workflow-sop/references/discuss.md"] },
      "outputs": [{ "path": "discuss_{param}.md", "template": "template://discuss.tmpl.md" }],
      "prepare": "agents-workflow.prepare_discuss",
      "gates": ["agents-workflow.check_outputs"]
    },
    "aw.revision": {
      "title": "快速迭代推進",
      "refs": { "docs": ["skill://workflow-sop/references/revision.md"] },
      "outputs": [{ "path": "revision_log.md", "template": "template://revision_log.tmpl.md", "description": "追加 ### [{param}] 迭代章節" }],
      "prepare": "agents-workflow.prepare_revision",
      "gates": ["agents-workflow.check_revision"]
    },
    "aw.handoff": {
      "title": "中斷現場凍結交接",
      "refs": { "skills": ["pause"], "docs": ["skill://workflow-sop/references/handoff.md"] },
      "outputs": [{ "path": "handoff.md", "template": "template://handoff.tmpl.md" }],
      "prepare": "agents-workflow.prepare_handoff",
      "gates": ["agents-workflow.check_handoff"],
      "on_resume": "agents-workflow.resume_handoff"
    },
    "aw.todo": {
      "title": "併入待辦事項閉合驗收",
      "refs": { "skills": ["todo"] },
      "outputs": [{ "path": "todo.md" }],
      "prepare": "agents-workflow.prepare_todo",
      "gates": ["agents-workflow.check_todo"]
    },
    "aw.research_frame": {
      "title": "命題拆解與評估判準定錨",
      "refs": { "skills": ["research"], "docs": ["skill://research/references/research.md"] },
      "outputs": [{ "path": "R{NN}_{param}.md", "template": "template://RXX_research_report.tmpl.md" }],
      "prepare": "agents-workflow.prepare_research",
      "gates": ["agents-workflow.check_research_frame"]
    },
    "aw.research_evidence": {
      "title": "現況基線與第一手取證",
      "refs": { "docs": ["skill://research/references/research.md"] },
      "outputs": [{ "path": "R{NN}_{param}.md", "description": "填妥 §2 客觀事實與現況基線" }],
      "gates": ["agents-workflow.check_research_evidence"]
    },
    "aw.research_analyze": {
      "title": "核心剖析與方案權衡",
      "refs": { "docs": ["skill://research/references/research.md"] },
      "outputs": [{ "path": "R{NN}_{param}.md", "description": "填妥 §3 機制剖析或候選方案權衡矩陣" }],
      "gates": ["agents-workflow.check_research_analyze"]
    },
    "aw.research_challenge": {
      "title": "反方壓力測試與風險邊界審視",
      "refs": { "docs": ["skill://research/references/research.md"] },
      "outputs": [{ "path": "R{NN}_{param}.md", "description": "填妥 §4 反方拷問、失效條件與翻盤閾值" }],
      "gates": ["agents-workflow.check_research_challenge"]
    },
    "aw.research_conclude": {
      "title": "結論收斂與流轉出口裁決",
      "refs": { "docs": ["skill://research/references/research.md"] },
      "outputs": [{ "path": "R{NN}_{param}.md", "description": "填妥 §5 結論與流轉出口簽核項" }],
      "gates": ["agents-workflow.check_research_conclude"]
    }
  },
  "composites": {
    "aw.research": {
      "title": "通用專題調研工作流",
      "chain": ["aw.research_frame", "aw.research_evidence", "aw.research_analyze", "aw.research_challenge", "aw.research_conclude"]
    }
  }
}
```

#### 角色 B：下游專案 0 行 Python 自訂工作流（直接掛載內建 `scaffold_outputs` 與 `check_outputs`，以模板待辦 `- [ ]` 自然驅動 `IN_PROGRESS` 人工停駐）

```json
{
  "actions": {
    "ops.target_list": {
      "title": "名單篩選與分級",
      "outputs": [{ "path": "outreach_targets.md", "template": "project://docs/_templates/outreach_targets.tmpl.md" }],
      "prepare": "agents-workflow.scaffold_outputs",
      "gates": ["agents-workflow.check_outputs"]
    },
    "ops.send_wave": {
      "title": "分區外聯素材定稿與寄送",
      "outputs": [{ "path": "outreach_{param}.md", "template": "project://docs/_templates/outreach_kit.tmpl.md", "description": "底部含 - [ ] 人工確認完成寄送簽核項" }],
      "prepare": "agents-workflow.scaffold_outputs",
      "gates": ["agents-workflow.check_outputs"]
    },
    "ops.report": {
      "title": "寄送追蹤與成效結算",
      "outputs": [{ "path": "outreach_report.md", "template": "project://docs/_templates/outreach_report.tmpl.md" }],
      "prepare": "agents-workflow.scaffold_outputs",
      "gates": ["agents-workflow.check_outputs"]
    }
  },
  "composites": {
    "ops.outreach": {
      "title": "台日雙波段實況主外聯工作流",
      "chain": ["ops.target_list", "ops.send_wave@tw", "ops.send_wave@jp", "ops.report"]
    }
  }
}
```

#### 角色 C：橫切工具模組單次定義無檔案門禁節點、透過頂層 `wires` 正交掛載（如 `knowledge-db`）

```json
{
  "actions": {
    "kdb.docs": {
      "title": "三層文檔與符號對齊守門",
      "refs": {
        "skills": ["documentation"],
        "docs": ["module://knowledge-db/assets/doc_governance_guide.md"]
      },
      "gates": ["knowledge-db.verify_plan_docs"]
    }
  },
  "wires": [
    {
      "node": "kdb.docs",
      "before": ["code.P07"],
      "scope": ["*"]
    }
  ]
}
```

#### 角色 D：領域能力包貢獻 `code.full`、繼承 `aw.research` 差量插隊 `code.research` 與純 SDK Python `@task`（`agents-workflow-coding`，完整細節見 `aw_coding.md`）

1. **`contributes/agents-workflow.json`（節錄）**：

```json
{
  "actions": {
    "code.P01": {
      "title": "需求規格轉譯",
      "refs": { "docs": ["skill://workflow-sop/references/code_p01_requirements.md"] },
      "outputs": [{ "path": "P01_requirements_spec.md", "template": "template://P01_requirements_spec.tmpl.md", "description": "獨立分檔，或合併寫入 P{XX}-{YY}_auto.md §1" }],
      "gates": ["agents-workflow-coding.gate_p01"]
    },
    "code.P02": {
      "title": "架構設計與影響面盤點",
      "refs": { "docs": ["skill://workflow-sop/references/code_p02_architecture.md"] },
      "outputs": [
        { "path": "P02_architecture_plan.md", "template": "template://P02_architecture_plan.tmpl.md", "description": "獨立分檔（同步預排 P06 草案），或合併寫入 P{XX}-{YY}_auto.md §2" }
      ],
      "gates": ["agents-workflow-coding.gate_p02"]
    },
    "code.P06": {
      "title": "自動化測試與實機驗收守門",
      "refs": { "skills": ["testing-sop"], "docs": ["skill://workflow-sop/references/code_p06_test.md"] },
      "outputs": [{ "path": "P06_test_plan.md", "template": "template://P06_test_plan.tmpl.md" }],
      "gates": ["agents-workflow-coding.gate_p06"]
    },
    "code.r_verify_api": {
      "title": "內外部實際 API 與既有源碼基線核實",
      "refs": { "docs": ["skill://research/references/code_research_guides.md"] },
      "outputs": [{ "path": "R{NN}_{param}.md" }],
      "gates": ["agents-workflow-coding.gate_r_verify_api"]
    },
    "code.r_impact": {
      "title": "架構相容性與呼叫端衝擊預檢",
      "refs": { "docs": ["skill://research/references/code_research_guides.md"] },
      "outputs": [{ "path": "R{NN}_{param}.md" }],
      "gates": ["agents-workflow-coding.gate_r_impact"]
    }
  },
  "composites": {
    "code.full": {
      "title": "標準軟體研發工作流",
      "chain": ["code.P01", "code.P02", "code.P03", "code.P04", "code.P05", "code.P06", "code.P07"]
    },
    "code.research": {
      "title": "軟體技術與架構實證調研工作流",
      "chain": ["aw.research"]
    }
  },
  "wires": [
    {
      "node": "code.r_verify_api",
      "after": ["aw.research_evidence"],
      "before": ["aw.research_analyze"],
      "scope": ["code.research"]
    },
    {
      "node": "code.r_impact",
      "after": ["aw.research_challenge"],
      "before": ["aw.research_conclude"],
      "scope": ["code.research"]
    }
  ]
}
```

2. **純 SDK Python 門禁 `@task` 實作範例（以 `IN_PROGRESS` 承載人工驗收停駐，純四態一致收斂）**：

```python
from core.surface.sdk import Module, SemanticUri, TaskContext, task
from yscb.agents_workflow.sdk import (
    AW_VERIFY_MARKDOWN_REF,
    PlanGateIssue,
    PlanGateRequest,
    PlanGateResult,
    VerifyMarkdownInput,
    extract_active_requirement_ids,
)


class AgentsWorkflowCodingModule(Module):
    id = "agents-workflow-coding"
    description = "Software engineering nodes and @task hooks for agents-workflow 2.0."

    @task(name="gate_p06", summary="Verify P06 test execution log, 1:1 traceability, and explicit UX sign-off.")
    def gate_p06(self, ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
        test_uri = req.plan_dir.join("P06_test_plan.md")
        if not ctx.vfs.exists(test_uri):
            return PlanGateResult(status="NOT_STARTED")

        md_outcome = ctx.call(
            AW_VERIFY_MARKDOWN_REF,
            VerifyMarkdownInput(
                file_uri=test_uri,
                template_uri=SemanticUri("template", "P06_test_plan.tmpl.md"),
            ),
        )
        if not md_outcome.ok or md_outcome.value is None:
            err_msg = md_outcome.error.message if md_outcome.error else "Markdown verification failed."
            return PlanGateResult(
                status="FAIL",
                files=("P06_test_plan.md",),
                issues=(PlanGateIssue(file="P06_test_plan.md", category="VERIFY_ERROR", message=err_msg, fix_hint="請檢查模板與檔案格式。"),),
            )
        md_out = md_outcome.value
        if md_out.issues:
            return PlanGateResult(status="FAIL", files=("P06_test_plan.md",), issues=md_out.issues)

        p01_files = next((s.files for s in req.ledger_steps if s.action_id == "code.P01"), ())
        if p01_files:
            req_text = ctx.vfs.read_text(req.plan_dir.join(p01_files[0]))
            test_text = ctx.vfs.read_text(test_uri)
            missing_ids = sorted(extract_active_requirement_ids(req_text) - extract_active_requirement_ids(test_text))
            if missing_ids:
                joined = ", ".join(missing_ids)
                return PlanGateResult(
                    status="FAIL",
                    files=("P06_test_plan.md",),
                    issues=(
                        PlanGateIssue(
                            file="P06_test_plan.md",
                            category="TRACEABILITY",
                            message=f"需求規格 '{p01_files[0]}' 中之 ID 未映射至測試計畫：{joined}。",
                            fix_hint=f"請於 'P06_test_plan.md' §1 補齊對應 {joined} 之測試案例。",
                        ),
                    ),
                )

        if md_out.unchecked_by_section.get("3", 0) > 0:
            return PlanGateResult(
                status="IN_PROGRESS",
                summary="自動化測試與追溯通過，待開發者驗收簽核",
                files=("P06_test_plan.md",),
            )

        return PlanGateResult(
            status="PASS",
            summary="自動化測試與實機驗收守門",
            files=("P06_test_plan.md",),
        )
```

### 3.4 註冊端靜態防呆與可視化檢驗

`aw 2.0` 與 `dev check` 於開發期自動執行五項靜態校驗：

1. **基礎 ID 禁含 `@` 與命名空間互斥校驗**：`actions` 與 `composites` 註冊字典基礎鍵名禁止含 `@`，且不得跨表重名。
2. **斷連引用與 `Composite@{param}` 向下廣播校驗**：`chain` 或 `wires` 引用取 `@` 前綴查表，不存在時以 `difflib` 提示候選名；對複合節點傳入 `{composite}@{param}` 時，驗證其展開鏈至少包含一顆可接收參數之葉功能節點並自動向下廣播。
3. **雙層無環與同實例防撞校驗**：攔截複合節點嵌套環路、`core.foundation.dag.compile_dag` 拋出之 `DagCycleError`，以及同一複合流程內重複出現相同 `instance_id`。
4. **資源、`*.tmpl.md` 與三鉤子 `TaskId` 存在性校驗**：靜態驗證所有 `refs.skills`、`refs.docs`、`outputs[*].template` URI，並透過 `core.tasks.list`（搭配 `dev check` 場景下對待檢源碼模組呼叫 `core.compile_contracts`）確認 `prepare / gates / on_resume` 之 `TaskId` 皆已合法註冊。
5. **`yscb aw workflow [node_id]` 一鍵預覽**：直接印出聚合後之攤平步階順序（含 `@param` 實例）、各步輸入／產物提示／三鉤子 `TaskId` 明細及 `ProvenanceGraph` 貢獻來源。