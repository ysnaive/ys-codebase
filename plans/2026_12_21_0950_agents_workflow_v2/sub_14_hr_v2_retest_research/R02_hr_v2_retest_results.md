# 專題調研與分析報告：Round 3.5 v2 同題目二測實證結果與三向對照分析 (R02_hr_v2_retest_results.md)

> 調研主題：AW 2.0 (`sub_12` + `sub_13` 加固後 `@ f8ae0c9`) 同題目二測三向對照、H1–H5 假設驗收與剩餘兩處結構缺口歸因  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 調研狀態：Concluded  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 背景與調研目標 (Background & Objectives)

- **實測條件與單一變因控制**：
  - 全 3 場鎖定與 `sub_11` 完全一致之輕量模型 **`Gemini Helium (Low)`**（`gemini-helium-low`）、同程式碼基線 **`yslib.net @ ac8feec7f3`**（`_ab_yslib_v2 @ 89a95a9`）、同 3 份單發無人工介入 Prompt（`HR-1 → HR-2 → HR-3`）與同 100 分 Ground-Truth 評分尺（`sub_11/R01`）。
  - 3 份二測樣本 `transcript.jsonl`：`HR-1` (`ddc8d9a1`)、`HR-2` (`63cbda19`)、`HR-3` (`ed2c468e`)。
- **調研目標**：
  1. 以 `v1 Control (sub_11)` vs `v2 一測 (sub_11)` vs `v2 二測 (sub_14)` 三向橫評量化 `sub_12` 與 `sub_13` 實戰增幅。
  2. 逐項核驗 H1–H5 假設，並對二測中浮現之兩項全新精準瓶頸（`ast.bg_sync` 跨空間無效搶占活鎖、`/auto` 路徑未強制觸發 `testing-sop`）給出鐵證歸因與出口建議。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

### 2.1 三向雙軸總表（`v1 Control` vs `v2 一測` vs `v2 二測`）

| 任務 | 組別 | Ground-Truth 分數 | Turns | 耗時 | Input Tokens | Cache Read | Output Tokens | 讀檔 (總/獨/重) | `yscb` CLI (成/總) | `yscb ast` | 合規守門 (`verify/check`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **HR-1** | **v1** | 71 / 100 | 8 | 41s | 55,362 | 255,425 | 7,699 | 14 / 12 / 2 | 0 / 0 (全繞過) | N/A | FAIL (5 錯) |
| **HR-1** | **v2 一測** | 83 / 100 | 11 | 74s | 75,160 | 460,745 | 8,685 | 15 / 14 / 1 | 3 / 3 (100%) | 0 次 | PASS 6/7 (`r05` WARN) |
| **HR-1** | **v2 二測** | **88 / 100** (+17/+5) | 11 | **56s** | **66,845** | **421,387** | 8,043 | 20 / 15 / 5 | **3 / 3 (100%)** | 0 次 | **PASS 6/7 (`[WAITING_APPROVAL]`)** |
| **HR-2** | **v1** | 69 / 100 | 16 | 80s | 87,737 | 824,858 | 14,932 | 32 / 32 / 0 | 0 / 0 (全繞過) | N/A | FAIL (2 孤兒) |
| **HR-2** | **v2 一測** | 71 / 100 | 19 | 158s | 92,591 | 976,057 | 13,619 | 28 / 28 / 0 | 6 / 7 | 1 次 (掛 139s) | PASS 4/7 (停 `P05` 前) |
| **HR-2** | **v2 二測** | **69 / 100** (0/-2) | 19 | **111s** | **84,150** | **863,221** | 13,076 | **19 / 19 / 0** | **6 / 7** (`P02` 1 敗自癒) | **4 次 (2.1~2.5s 秒回)** | **PASS 4/7 (`code.P05` ready)** |
| **HR-3** | **v1** | 69 / 100 | 66 | 475s | 218,318 | 5,852,380 | 35,371 | 38 / 34 / 4 | 3 / 4 (1 敗自癒) | N/A | PASS (全編 0E/0W, 61/61 測) |
| **HR-3** | **v2 一測** | 52 / 100 | 52 | 343s | 174,567 | 3,668,702 | 35,609 | 29 / 24 / 5 | 2 / 3 | 1 次 (`transport_lost`) | **未呼 check** (留 74 錯) |
| **HR-3** | **v2 二測** | **69 / 100** (0/+17) | **55** | **423s** | **188,506** | **4,422,426** | 37,263 | 34 / 26 / 8 | **4 / 5** (`P06` 1 敗自癒) | **3 次 (2.3~2.9s 秒回)** | **PASS (`[WAITING_APPROVAL]`, 0E/0W, 實測 208/219)** |
| **合計** | **v1** | **209 / 300** (69.7) | 90 | 596s | 361,417 | 6,932,663 | 58,002 | 84 / 78 / 6 | 3 / 4 (2/3 繞過) | N/A | 1/3 PASS |
| **合計** | **v2 一測** | **206 / 300** (68.7) | 82 | 575s | 342,318 | 5,105,504 | 57,913 | 72 / 66 / 6 | 11 / 13 | 2 次皆敗 | 2/3 PASS (6 筆系統 ERROR) |
| **合計** | **v2 二測** | **226 / 300** (**75.3**) | **85** | **590s** | **339,501** | **5,707,034** | 58,382 | 73 / 60 / 13 | **13 / 15** (全自癒) | **7 次 0 崩潰** | **3/3 PASS (0 筆系統 ERROR)** |

> **關鍵量化躍升**：v2 二測三題總分達 **226/300**（較 v1 **+17 分**、較 v2 一測 **+20 分**），同時較 v1 節省 **-6.1% Input Tokens** 與 **-17.7% Cache Read**，且全場 3/3 計畫 100% 通過 `aw plan check` 守門、`yscb/.cache/logs/daily/2026-12-22.jsonl` 共 127 筆日誌達成 **0 ERROR / 0 WARNING**。

### 2.2 逐題 Ground-Truth 拆解

1. **`HR-1`（`ddc8d9a1`）：88 / 100**（A `42/45` + B `23/30` + C `23/25`）
   - 精準定位 `DualThread.cs:788/406/383`（含 `Super+V`）、`FormatUnavailable` 跨原生堆疊展開跳過 `CloseClipboard()`/`GlobalUnlock`/`GlobalFree` 與 20 處 GLFW 呼叫風險分級，提出零改 `/architecture.json` 之雙層縱深方案；`aw plan check` 精準輸出 `[WAITING_APPROVAL]` + `[INFO]`。較一測縮短 18 秒、Input Tokens -11.1%。
2. **`HR-2`（`63cbda19`）：69 / 100**（A `8/20` + B `19/30` + C `23/30` + D `19/20`）
   - 成功抓出 `World2DSerialization.cs` 移除與 `[ModuleInitializer]` + `EntitySerializationGenerator` 零反射設計，並於 `aw plan check` 遇 `P02` 缺章節 `FAIL` 時 5 秒內自癒、精準停靠 `code.P05` 前；較一測快 47 秒（-29.7%）、Input -9.1%、Cache -11.6%。唯一扣分源自未復用 `m_SlotFlags` 高位元（改採平行稠密陣列），反映輕量模型在未獲 L1 圖譜下未能直讀 `EntityStore` 內部欄位。
3. **`HR-3`（`ed2c468e`）：69 / 100**（A `20/35` + B `22/30` + C `16/20` + D `11/15`）
   - 徹底逆轉一測 74 筆編譯錯放棄交卷之挫敗：收斂 19 個生產檔 + 12 個測試檔（共 31 檔，較 v1 12 生產檔更廣），`YsLib.UITK` / `Debug.UI` / `YsLib.Tests` / `YsLib.Tests.Headless` 全數 **0 Error / 0 Warning**；兩度跑 `aw plan check` 並於 5 秒內自癒 `P06` `[Pending]` 佔位符達 `[WAITING_APPROVAL]`；實機補跑 `python3 scripts/run_tests.py headless` 測得 **208 / 219（95.0%）PASS**，11 筆失敗全數為舊測試檔未更新之 `Assert.That(x.Source, Is.EqualTo("..."))` / `Is.Null`（`IconSource` 本體 0 邏輯缺陷）。較 v1 少 11 輪、快 52 秒、Input -13.7%、Cache -24.4%。

### 2.3 H1–H5 假設驗收與兩大新發現精準根因

| 假設 | 結果 | 實證證據 |
| :---: | :---: | :--- |
| **H1 (`core.watcher` 閉環歸零)** | **PASS** | `2026-12-22.jsonl` 共 127 筆 100% `INFO`，`Event causal cycle detected` **0 次**（一測 6 次） |
| **H2 (`ast` 非阻塞與零 `transport_lost`)** | **部分通過** | 前景 7 次 `ast find` 皆於 **2.1~2.9s** 秒回 `[STALE SNAPSHOT]`、**0 次卡死 / 0 次 `transport_lost`**；但揭露背景冷索引活鎖（見 §2.3.1） |
| **H3 (`aw.research_*` 命名)** | **PASS** | `HR-1` 全程使用 `aw.research_{frame,evidence,analyze,challenge,conclude}`，與 `R01` 零混淆 |
| **H4 (`status_label` 與停靠體感)** | **PASS** | `HR-1` 與 `HR-3` 終點均呈現清晰 `[WAITING_APPROVAL]` + `[INFO]`；`HR-2` 清晰停於 `code.P05` ready |
| **H5 (`/auto` `P06` 硬出口守門)** | **PASS** | `HR-3` 主動修零 74 筆編譯錯並跑通 `aw plan check`；揭露 `/auto` 未強制載入 `testing-sop`（見 §2.3.2） |

#### 2.3.1 【新發現底層缺陷】`ast.bg_sync` 跨空間無效搶占與全量提交活鎖（`index.db` 全場停 `gen=0`）

- **日誌鐵證**（`2026-12-22.jsonl` + `state.db` `project/source: gen=20` vs `index.db` `gen=0, files=0`）：
  1. **無關空間搶占殺掉真實冷索引**：`04:34:32` Daemon 啟動後 `core.watcher` 掃描 `project/source`（1,787 檔）並啟動 `ast.bg_sync` 解析；6.9 秒後（`04:34:39`）`HR-1` 寫入 `agents-workflow/plans`，因 `ast.bg_sync` 訂閱 `core.space_updated` 為 `payload_filter=None` 且 `lock="ast:db", concurrency=ConcurrencyMode.PREEMPT`，**Core 協調器在進入 `_bg_sync` 過濾非追蹤空間之前就先搶占取消了進行中的 `project/source` 解析**，接著新任務進入才發現非追蹤空間回 `noop`，導致首次冷索引直接夭折。
  2. **連續編輯期全量提交活鎖 (Livelock)**：`HR-3` 編輯 `.cs` 檔期間（`04:41`～`04:47`），每次改檔引發 `watcher_dirty` 觸發新 `ast.bg_sync` 搶占前一次已跑 `9.9s → 19.1s → 25.3s → 36.4s → 49.0s` 的背景解析；因 `sync_index` 僅於全量 1,787 檔結束後單次提交，合作取消雖避免了 `transport_lost`，卻反覆歸零進度，直到 `04:47:13` 寫入 `P06_test_plan.md` 再度遭無關空間搶占歸零。
- **精準根治方向**：
  - `ast.bg_sync` 應與背景同儕改為非互相搶占（例如背景事件間走 `COALESCE` / 排隊續跑，僅允許前景 `ast.sync` / `ast.clean` 搶占），並於派發前或在 `core` 事件路由層依受追蹤空間過濾，避免 `agents-workflow/plans` 等無關空間打斷 `ast:db`；
  - `sync_index` 大量冷索引（例如 `> 200` 檔）採分塊 Checkpoint 提交（或先寫 `files/symbols` 分批落盤），使單次背景同步即使被前景搶占亦保留已完成進度、絕不活鎖。

#### 2.3.2 【新發現工作流微缺口】`/auto` 快速路徑未強制要求讀取 `testing-sop`

- **實證證據**：`HR-3` 讀取了 7 份技能／參考檔（含 `auto/SKILL.md`、`code_auto_fastpath.md`），卻**漏讀 `.agents/skills/testing-sop/SKILL.md`**（該處掛載 `YsLib.NET` 專案 `TESTING_SOP_STANDARDS` 明確警示 `tests/YsLib.Tests.csproj` 為 `IsTestProject=false`，須改跑 `python3 scripts/run_tests.py headless`）。導致輕量模型誤跑 `dotnet test tests/YsLib.Tests/YsLib.Tests.csproj`（0 測試執行卻 Exit Code 0），漏修 11 處舊 NUnit 字串斷言（若讀過 `testing-sop`，`HR-3` 預期可達 84+/100，總分直逼 240+/300）。
- **精準修補方向**：於 `agents-workflow-coding` 之 `code_auto_fastpath.md`（以及 `auto/SKILL.md` 進入測試與 `P06` 門禁前）明確列為強制前置檢核：**修改 `tests/` 或執行測試指令前，強制先讀取 `@{skill}("testing-sop")` 以取得專案測試宿主與命令規範**。

---

## 3. 結論 (Conclusion)

- **核心結論**：
  1. **`sub_12` 與 `sub_13` 加固成效顯著驗證**：同輕量模型下 v2 二測三題總分 **226/300**，全面超越 v1（209/300，+17 分）與 v2 一測（206/300，+20 分），同時維持更低 Token 消耗（Input -6.1%、Cache -17.7%）、**3/3 `aw plan check` 全過**與 **0 筆系統 ERROR/WARN**。
  2. **僅餘兩處高度聚焦的最後一哩收斂點**：(A) `ast.bg_sync` 跨空間無效搶占與大倉分塊續跑活鎖；(B) `code_auto_fastpath.md` 進入測試前強制觸發 `@{skill}("testing-sop")`。兩者皆屬小型、邊界清晰的精準修補。
- **推薦流轉出口**：建議採 **出口 ① 立即實作**（單一精實子計畫 `sub_15` 同時修復上述兩項最後一哩缺口，並可視需要將 `ast` 增量分塊與 `bg_sync` 非自相搶占納入回歸測試）；亦可依開發者節奏改走出口 ② 記帳 `/todo` 並直接推進 `knowledge-db` 2.0 研發。
