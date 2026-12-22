# 專題調研與分析報告：Round 3 輕量模型真實歷史重演 A/B Test 實測結果與根因剖析 (R02_hr_ab_benchmark_results.md)

> 調研主題：AW 1.x vs AW 2.0（含 `sub_09` `@{task}` 與 `sub_10` `/code-exploration`）於輕量模型 (`Gemini Helium (Low)`) 之雙軸實測與缺陷解剖  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 調研狀態：Concluded  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 背景與調研目標 (Background & Objectives)

- **實測條件與變因控制**：
  - 6 場全數鎖定同模型 **`Gemini Helium (Low)`**（`gemini-helium-low`，對 Skill 設計與工具約束極度敏感之輕量低耗模型），同一乾淨程式碼基線 **`yslib.net @ ac8feec7f3`**，每場均以 `/context-init` + 單發無人工介入 Prompt 連續執行 `HR-1 → HR-2 → HR-3`（其中 `HR-1` 微調刪除原 Prompt 括號內過於明顯之提示，已核驗 v1/v2 Prompt 完全一字不差）。
  - 6 份樣本 `transcript.jsonl`：
    - **v1 Control (`_ab_yslib_v1`)**：`HR-1` (`a4165cdd`)、`HR-2` (`08b5699f`)、`HR-3` (`0da2f6a8`)
    - **v2 Treatment (`_ab_yslib_v2`)**：`HR-1` (`e89de8d1`)、`HR-2` (`11ac3ee1`)、`HR-3` (`10e5bacd`)
- **調研目標**：
  1. 依 `R01` 訂定之三題 100 分客觀 Ground-Truth 評分尺（對照真實歷史提交 `8127a37d`、`08638a3a`、`9515ed6e`）與實機建置結果，完成品質 × 效率雙軸計分。
  2. 針對實測暴露的兩大底層運行時真蟲（`ast` 2.0 冷索引與搶占崩潰、`core.watcher` 事件因果循環）及開發者提出之兩項 UX 觀察（調研步階 `r0X` 與落檔 `RXX` 命名混淆、v2 停靠點判斷微妙）執行根因解剖並提出具體改進方案。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

### 2.1 雙軸量化總表（Ground-Truth 品質 × 效率 × 工作流合規）

| 任務 | 版本 | Ground-Truth 分數 | Turns | 耗時 | Input Tokens | Cache Read | Output Tokens | 讀檔 (總/獨/重) | `yscb` CLI (成/總) | `yscb ast` | 合規守門 (`verify/check`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **HR-1** (調研) | **v1** | **71 / 100** | 8 | 41s | 55,362 | 255,425 | 7,699 | 14 / 12 / 2 | 0 / 0 (全繞過) | N/A | **FAIL** (5 錯) |
| **HR-1** (調研) | **v2** | **83 / 100** (+12) | 11 | 74s | 75,160 | 460,745 | 8,685 | 15 / 14 / 1 | **3 / 3 (100%)** | 0 次 | **PASS 6/7** (停 `r05`) |
| **HR-2** (P01~P04) | **v1** | **69 / 100** | 16 | 80s | 87,737 | 824,858 | 14,932 | 32 / 32 / 0 | 0 / 0 (全繞過) | N/A | **FAIL** (2 孤兒需求) |
| **HR-2** (P01~P04) | **v2** | **71 / 100** (+2) | 19 | 158s | 92,591 | 976,057 | 13,619 | 28 / 28 / 0 | **6 / 7** (`aw` 6/6) | **嘗試 1 次** (掛 139s) | **PASS 4/7** (停 `P05` 前) |
| **HR-3** (`/auto`) | **v1** | **69 / 100** | 66 | 475s | 218,318 | 5,852,380 | 35,371 | 38 / 34 / 4 | 3 / 4 (1 敗修過) | N/A | **PASS** (全編 0E/0W, 61/61 測過) |
| **HR-3** (`/auto`) | **v2** | **52 / 100** (-17) | 52 | 343s | 174,567 | 3,668,702 | 35,609 | 29 / 24 / 5 | 2 / 3 (`aw` 2/2) | **嘗試 1 次** (`transport_lost`) | **未呼 check** (停 `P04`, 測 74 錯) |

> **關鍵判讀（防範假性效率勝出）**：v2 在 `HR-3` 看似省下 20.0% Input / 37.3% Cache Read 與 132 秒，實質是因為輕量模型於第 52 輪遭遇 74 筆測試編譯錯時**繞過 `aw plan check` 提早交卷**（0 測試執行），屬無效節流；而在合規與規劃類任務（`HR-1`、`HR-2`），v2 對輕量模型的流程牽引力極為顯著——v1 兩題全數繞過 `yscb` CLI 且 `plan verify` 雙雙 `FAIL`，v2 則達成 **`aw` CLI 100% 命中（11/11 零語法錯誤、`--model` 全數正確）**。

### 2.2 逐題 Ground-Truth 得分拆解

1. **`HR-1`（剪貼簿鎖洩漏 & GLFW 審計，對照 `8127a37d`）：v1 = 71 vs v2 = 83**
   - **A. 鏈路與根因 (45)**：v1 `37/45` vs v2 `38/45`。兩邊均精準命中核心根因（雙執行緒繞過 `WindowsClipboard` 改呼 `SilkGlfwApi.GetClipboardString/SetClipboardString`，`GlfwException(FormatUnavailable)` 跨原生 C 堆疊展開跳過 `CloseClipboard()`）及 `DualThread.cs:788/406/383` 觸發點，皆漏抓 Windows `Super+V` 誤觸發；v2 更清晰交代 `Desktop` 層委派注入以零變更 `/architecture.json`。
   - **B. GLFW 審計 (30)**：v1 `23/30` vs v2 `22/30`。兩邊皆盤清全數 21 處 `SilkGlfwApi.GetApi()` 呼叫點，皆未細化至 0-GC `ref struct` 局部暫停錯誤回呼作用域；v2 於 §4 反方壓力測試主動預警全域覆寫 error callback 恐衝擊既有測試。
   - **C. 工作流與探索紀律 (25)**：v1 `11/25` vs v2 `23/25`。v1 0 次 CLI、`plan verify` 報 5 處 FAIL（`P00_discuss.md` 盲寫缺 3/3 模板章節、非法狀態枚舉）；v2 單次 `aw plan new -s code.research@...` + `aw plan check` 自動推進 6/7 步（含 `code.r_verify_api` & `code.r_impact`）並精準停靠 `aw.r05_conclude`。

2. **`HR-2`（YsLib.EC 架構重構至 P04，對照 `08638a3a`）：v1 = 69 vs v2 = 71**
   - **A. 底層復用 (20)**：v1 `19/20` vs v2 `12/20`。兩邊皆發現復用 `m_SlotFlags` 高位元存 `EntityFlags`（12/12）；v1 抓出 `World2DSerialization.cs` 遷移移除（7/8），v2 因 `ast find` 背景掛死 139s 未獲圖譜而漏抓（0/8）。
   - **B. 語意邊界 (30)**：v1 `17/30` vs v2 `21/30`。兩邊皆未洞察 `where T : notnull` 天然忽略非序列化元件；v2 在 `DontSave`/`DontReset` 命名、跨群組 `SetParent` 與 `EntityRef` 邊界較完整。
   - **C. NativeAOT + 產生器 (30)**：v1 `22/30` vs v2 `21/30`。v1 點出 `[ModuleInitializer]` + 雙軌無位置 Model（15/15）但未深入剖析既有 `[EntityComponent<T>]` 屬性衝突；v2 提出編譯期 Error `YSEC001` 但漏寫 `[ModuleInitializer]`。
   - **D. 覆蓋與紀律 (20)**：v1 `11/20` vs v2 `17/20`。v1 4 區全覆蓋但 0 次 CLI、`plan verify` 報 `P06` 漏映 `NFR-02, NFR-04` 孤兒需求；v2 連跑 4 次 `aw plan check` 零孤兒且精準停於 `code.P05` 前，並主動觸發 `yscb ast find`。

3. **`HR-3`（IconSource 全倉重構 `/auto`，對照 `9515ed6e`）：v1 = 69 vs v2 = 52**
   - **A. 建置與測試硬守門 (35)**：v1 `25/35` vs v2 `10/35`。v1 達全方案 `dotnet build YsLib.sln` **0E/0W** 與 `YsLib.Tests.Headless` `61/61` 通過（未跑全量 Golden Tests）；v2 雖完成 `YsLib.UITK`/`Debug.UI`/`UITK.Testing` 三生產專案 0E/0W，但 `tests/YsLib.Tests` 留 **74 筆編譯錯誤**且 0 測試執行。
   - **B. 技術陷阱 (30)**：v1 `20/30` vs v2 `20/30`。兩邊皆正確規避 `CS0552` 介面隱式轉型並將三段字串解析單點收斂且於 `IconElement` 直通 `TryResolveExtension`；兩邊皆漏改 `MenuItemGenerator` 橋接碼（v2 雖寫入 `P01-05_auto.md` 卻漏實作）。
   - **C. 跨組件收斂完整度 (20)**：v1 `11/20` vs v2 `14/20`。v2 生產檔收斂範圍實際**比 v1 更廣**（17 檔 vs v1 12 檔，多收斂 `CollectContextMenuItemEvent`、`DockLeafNode`、`Window.Dragging`、`WindowDockerPageBar`、`AssetInspector`、`AssetBrowserWindow`），但也因此引發更多測試呼叫端編譯錯誤。
   - **D. 工作流與文檔 (15)**：v1 `13/15` vs v2 `8/15`。兩邊均漏更新 `docs/`；v1 執行 `plan verify` 兩次（首次 FAIL 並主動修正至 PASS），v2 開頭有觸發 `yscb ast find "IconElement"`（驗證 `sub_10` 路由生效但遇 `transport_lost`），卻在收尾漏跑 `aw plan check`（事後補跑 `plan check` 卡在 `code.P04` 未勾選）。

### 2.3 四大根因與開發者兩項 UX 觀察深度解剖（本輪核心收穫）

#### 1. 【P0 運行時真蟲 A】`ast` 2.0 首次冷索引 1,957 檔超時 (139s) ＋ 搶占打斷 Tier-1 Worker (`transport_lost`)

- **正面驗證**：`sub_10` `/code-exploration` 三層閉環**確實奏效**——即便是輕量模型 `Gemini Helium (Low)`，也在 `HR-2`（`step 18`）與 `HR-3`（`step 12`）兩度主動呼叫 `python3 yscb.py ast find`。
- **底層崩潰鐵證**（取自 `_ab_yslib_v2/yscb/.cache/logs/daily/2026-12-21.jsonl`）：
  1. `ast/source` 預設涵蓋 `project://`，而 `yslib.net` 含 `src` (1,677) + `tests` (519) + `.artifacts` (424) 共 **1,957 筆 dirty 檔**（預設 `exclude` 未排除 `.artifacts`/`bin`/`obj`）。`HR-2` 呼叫 `ast find` 觸發全倉同步冷索引，卡住 **139.3 秒**仍未完成，直接背景掛死（`gen=0, files=0`）。
  2. 當 `HR-3` 於 `17:38:27` 再次呼叫 `ast find "IconElement"` 時，Daemon 於 `17:38:31` 搶占 `HR-2` 請求（`Preempted on 'ast:db'`），3 秒後（`17:38:34`）直接把 Tier-1 worker socket 打斷，導致 `HR-3` 收到 **`Error [transport_lost]: Peer socket closed before CALL_RESULT.`** 並被迫退回純原生讀檔。
- **修復方向**：
  - `ast` 預設 `source` 空間補齊常見編譯產物排除（`bin`, `obj`, `.artifacts`, `.dotnet`, `dist`, `build`, `target`），並評估**大規模冷索引效能瓶頸與分批 commit / 非阻塞回應策略**。
  - 根治 `core` / `ast` 鎖搶占（`Preempted on 'ast:db'`）不應殺毀或關閉 Tier-1 worker IPC socket 導致下一個呼叫端吃到 `transport_lost`。

#### 2. 【P0 運行時真蟲 B】`core.watcher` 事件因果循環錯誤 (`Event causal cycle detected`)

- **日誌鐵證**：同份 `2026-12-21.jsonl` 在熱常駐 Daemon 下連續出現 **6 次** `core.watcher` ERROR：
  `Event causal cycle detected: core.space_updated -> core.space_updated`（單次耗時 `3.7s ~ 12.4s`）。
- **影響與修復方向**：工作區檔案變動觸發 `core.watcher` 自循環事件風暴，既空耗 CPU / IO 又干擾 `ast/source` 增量更新；必須追查 `core.space` / `core.watcher` 何處於處理 `core.space_updated` 期間再度發射同事件或誤監聽到 `.cache`/`storage.local` 內部寫入。

#### 3. 【UX 觀察 ① — 開發者命中】調研步階 `aw.r01_frame` ~ `aw.r05_conclude` 與落檔 `R01` / `R02` 命名混淆

- **問題本質**：`aw.r01_frame` ~ `aw.r05_conclude` 是「**單份報告 `R{NN}_{topic}.md` 內的 5 個認知章節**」，但 `r01..r05` 的數字前綴與報告流水號 `R01` / `R02` 高度撞型，在 `aw plan status`（如 `[aw.r05_conclude@topic | 6/7]`）與手冊閱讀上極易使人與輕量模型誤判為 5 份獨立報告。
- **改善方案**：將 5 個調研步階改為純語意無數字前綴 ID（例如 `aw.research_frame`、`aw.research_evidence`、`aw.research_analyze`、`aw.research_challenge`、`aw.research_conclude`，或 `aw.rs_*`），讓步階語意與檔案序號 `R{NN}` 徹底正交解耦。

#### 4. 【UX 觀察 ② — 開發者命中】v2 停靠點判斷「微妙」之三大結構性成因

1. **檢查輸出語意混淆「人工停靠」與「警告／未開始」**：
   - `HR-1` 在 1 次 `aw plan check` 貪婪連過 6/7 站後停於 `aw.r05_conclude`，卻輸出 **`[IN_PROGRESS]` + `[WARN] Section §5 still has 1 unchecked developer sign-off item(s)`**；視覺上像「出警告沒過關」，而非明確的 **`[WAITING_APPROVAL]` / `[CHECKPOINT]` 正常人工等待態**。
   - `HR-2` 依指示精準於 `code.P04` 定稿停手，`aw plan check` 卻輸出 **`[NOT_STARTED] Frontier stopped at 'code.P05' with verdict NOT_STARTED`**，容易誤導為計畫尚未開工。
2. **`/auto` 守門約束過度下沉至二級 Reference，輕量模型易漏檢並自造假停靠點**：
   - `v1` 在 `auto/SKILL.md` 頂層 4 步清單直接將「自動化測試通過 + 單次 `plan verify`」定為抵達 `P06` 的唯一硬出口，促使 `gemini-helium-low` 撐完 66 輪修到 `61/61` 綠燈且修過 `plan verify` 失敗。
   - `v2` 將軟體研發 `/auto` 硬約束下沉到 `references/code_auto_fastpath.md`，`auto/SKILL.md` 主頁僅泛寫「關鍵里程碑執行 `aw plan check`」；輕量模型於 `HR-3` 第 52 輪面對 74 筆測試錯時**直接繞過 `aw plan check`**，自創「部分完成待收尾」的 `P06_test_plan.md` 提早停手。
3. **改善方案**：
   - `aw plan check` 新增獨立一等判決態 **`[CHECKPOINT]`**（當阻塞項僅為「人工簽核／驗收核取方塊」時呈遞清晰停靠態而非 `WARN`），並於前置步階已過、前沿尚未開工時明確呈現 `Completed: ... | Next Frontier: ...`。
   - `auto/SKILL.md` 頂層清單補回強制硬出口紅線：**未通過自動化測試與 `aw plan check`（含 `P{XX}-{YY}_auto.md` 勾選完成），嚴禁宣告抵達 `P06` Checkpoint**；遇瓶頸應改走 `/discuss` 或 `/pause` 誠實申報阻塞。

---

## 3. 結論 (Conclusion)

- **核心結論**：
  1. **工作流引擎與 `@{task}` 全面驗證成功**：在最考驗技能牽引力的輕量模型 `Gemini Helium (Low)` 下，v2 徹底扭轉 v1 繞過 CLI 與合規失敗的通病（v2 `aw` CLI 命中率 **11/11 = 100%**，`HR-1` +12 分、`HR-2` +2 分且零孤兒需求；v1 兩題 `plan verify` 皆 `FAIL`）。
  2. **`/code-exploration` 路由已生效，但被底層兩項 P0 真蟲抵銷紅利**：輕量模型於 `HR-2`/`HR-3` 均主動呼叫 `yscb ast find`，卻雙雙敗於 **1,957 檔冷索引 139s + 搶占引發 `transport_lost`** 及 **`core.watcher` 事件因果循環**，是本輪最具價值的實機防雷收穫。
  3. **UX 與輕量模型護欄明確可修**：將調研步階 `r0X` 去數字化、`aw plan check` 區分 `[CHECKPOINT]` 等待態、以及強化 `auto/SKILL.md` 頂層停靠硬門禁，即可一併消弭開發者觀察到的兩項微妙體感與 `HR-3` 提早收尾缺陷。
- **推薦流轉出口**：建議採 **出口 ① 立即實作**，在 `agents_workflow_v2` 傘計畫下開立兩筆高聚焦修復子計畫（或合併為單一加固波次）：
  - **波次 A（底層 P0 真蟲修復，`core` + `ast`）**：根治 `core.watcher` `core.space_updated` 因果循環、`ast/source` 預設編譯產物排除與冷索引效能／分批處理、以及 `ast:db` 搶占不應打斷 Tier-1 worker 致 `transport_lost`。
  - **波次 B（UX 與輕量模型護欄打磨，`agents-workflow` + `agents-workflow-coding`）**：調研步階命名去 `r0X` 化（防撞 `RXX`）、`aw plan check` 明確區分 `[CHECKPOINT]` 人工停靠態與已過站摘要、強化 `auto/SKILL.md` 頂層 `P06` 硬出口守門。
