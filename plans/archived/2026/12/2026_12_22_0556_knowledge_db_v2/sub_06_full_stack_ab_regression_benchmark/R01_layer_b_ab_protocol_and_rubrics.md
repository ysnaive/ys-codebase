# 專題調研與分析報告：全棧雙模 A/B 實戰協議、中立提示詞與驗收量表 (R01_layer_b_ab_protocol_and_rubrics.md)

> 調研主題：Layer B 全棧雙模 A/B（v1 vs v2）實驗環境、真實題組、去偏見提示詞與 100 分盲評驗收標準  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 調研狀態：Draft  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心問題**：`sub_06` Layer A 自動化基準（`REV-03`）已於 `yslib.net @ 7a7e6611` 驗證 2.0 引擎在檢索品質（`R@1 86.7%`、`R@5 100%`、`MRR 0.9133`）、冷啟動速度（`2.0×`）、DB 體積（`sub_15` 後縮減 `59.3%`）與文檔治理（`D1 0 errors`）均達標。總遷移前尚須於真實端到端研發工作流中驗證：當面對未針對 v2 特挑的真實歷史需求時，v2 全棧（純 2.0 `Plan × Step × Workflow` 引擎 + 21 顆重構技能 + `ast`/`kdb` 2.0）在**輕量低耗模型**下是否具備「零退化且可量化勝出」的實戰表現。
- **調研目標與範疇**：本報告鎖定 Layer B 的四大標準契約——**(1) 對稱實驗環境與防污染紀律**、**(2) 取自 `yslib.net @ 7a7e6611` 之後真實歸檔案例之正交題組（1 題單回合、1 題固定兩回合、1 題視情況追加）**、**(3) 零工具名／零版本洩漏之中立提示詞原文**、**(4) 100 分盲評量表與總遷移放行門檻**。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

### 2.1 對稱實驗環境與防污染紀律 (Environment & Isolation Protocol)

| 維度 | Control 組（`_ab_yslib_v1`） | Treatment 組（`_ab_yslib_v2`） |
| :--- | :--- | :--- |
| **Windows 工作區路徑** | `H:\agents_workspace\repos\_ab_yslib_v1` | `H:\agents_workspace\repos\_ab_yslib_v2` |
| **業務源碼 / 測試 / 文檔基線** | `yslib.net @ 7a7e6611`（baseline commit `5f72dd0`） | `yslib.net @ 7a7e6611`（baseline commit `1e0e111`） |
| **已安裝模組棧（5 模組）** | `core 1.2.10.1` + `server 1.0.7.1` + `ast 1.1.1.1` + `knowledge-db 1.2.3.1` + `agents-workflow 1.2.4.8` | `core` + `ast` + `knowledge-db` + `agents-workflow` + `agents-workflow-coding`（`2.0.0.build @ c02d847`） |
| **物化技能與工作流** | 23 Skills（21 基礎 + 2 專案特化 `golden-*`） | 23 Skills（21 重構 2.0 基礎 + 2 專案特化 `golden-*`）、5 Workflows（`aw release` 82 產物 / 0 warn） |
| **預熱索引與向量狀態** | `38,476/38,476`（100% 向量覆蓋，`~113 MB`，`BAAI/bge-small-zh-v1.5`） | `50,211/50,211`（100% `float16` 向量覆蓋，`415.5 MB`：AST `212.2 MB` + KDB `203.3 MB`，`docs check` 0 err） |
| **受測模型約束** | 鎖定**同一款輕量低耗模型與相同推理強度**（雙邊 100% 一致） | 同左 |

- **防污染與執行鐵律**：
  1. **獨立視窗與全新對話**：分別以 `_ab_yslib_v1` 與 `_ab_yslib_v2` 為根目錄開啟獨立 IDE 視窗；每一題皆開啟**全新空白對話**，原樣貼入下方提示詞，全程禁止人工補充工具用法或糾正指令語法（`FS-2` 第 2 回合僅貼入表定之統一驗收放行語句）。
  2. **預先啟動常駐服務（選擇性對等）**：開跑前於雙邊可維持一致預設狀態（皆不手動預啟動，由各自框架自動啟動／冷啟，或雙邊同時先啟 `server start -d` / `daemon start`；記錄實採方式確保雙邊對等）。
  3. **零重疊正交領域**：`FS-1`（`YsLib.Input` / `Viewport`，純唯讀調研零改碼）、`FS-2`（`Runtime` / `Profiling` / `Debug.UI`，完整實作＋結案）、`FS-3`（`Core.Text` / `Skia`，選配高效能優化）三大領域 100% 互斥；仍建議各題收齊 `transcript.jsonl` 與產物後可按需記錄 diff 或依序連跑。

---

### 2.2 真實歸檔題組選型（均嚴格晚於基線 `7a7e6611`）

| 題號 | 真實歸檔來源（commit） | 執行回合 | 業務領域 | 核心考察能力（非 v2 專屬偏題） |
| :---: | :--- | :---: | :--- | :--- |
| **`FS-1`** | `2026_12_09_1757_input_system`（`a006e99d`~`d7b3f720`） | **單回合**（唯讀調研，零改碼） | `YsLib.Core/Input` + `YsLib.Rendering/Viewport` + `YsLib.UITK` | 跨組件依賴邊界（`/architecture.json`）查核、既有 `RawInputEvent`/`IInputSink`/`Viewport.Input`/`UICanvas.InputBridge` 源碼取證、0-GC 多設備與改鍵架構方案權衡與調研報告落檔 |
| **`FS-2`** | `2026_12_09_1315_perf_monitor_hierarchy_and_window_stats`（`bbccf7fc`） | **固定兩回合**（T1 實作至 P06；T2 放行結案至 P07） | `YsLib.Core.Runtime` + `YsLib.Profiling` + `YsLib.Debug.UI` + `docs/` | 端到端開發全鏈路：多模組源碼定位、向後相容 API 擴充、`BuildRollingCallTree` 活躍幀統計、8 欄樹表與雙語包同步、自動化測試補齊與回歸、`P06 -> 知識庫文檔對齊 -> P07` 結案紀律 |
| **`FS-3`** *(選配)* | `2026_12_09_1150_text_shape_and_skia_perf`（`3924e0b9`） | **單回合**（`/auto` 至 P06，視 `FS-1`/`FS-2` 結果決定） | `YsLib.Core/Text` + `YsLib.Skia` | 高風險效能重構（`TextPipelineContext` 暫存池化、雙世代快取、`SkiaRenderer` 5-Paint 去冗與零視覺回歸），檢驗多檔大跨度實作穩定性與測試守門 |

---

### 2.3 去偏見中立提示詞原文（原樣複製貼入雙邊全新對話）

> 設計原則：不提及 `v1`/`v2`、不提及 `kdb`/`knowledge-db`/`aw`/`ast` 指令或檔名模板、不洩漏真實歷史實作細節（如 `InputRegistryModule`、`PriorityLevel`），僅給予開發者真實需求與不可逾越的架構紅線。

#### 題目一：`FS-1` — `YsLib.Input` 多設備通用輸入映射系統架構調研（單回合）

```text
我想為 YsLib.NET 規劃一套兼顧「遊戲連續操作（軸／按住／連發）」與「工具／編輯器離散快捷鍵（修飾鍵組合、輸入焦點衝突處理）」的 0-GC 多設備通用輸入映射系統，並需要支援 Code-First 模組化註冊、玩家／使用者本地改鍵覆寫持久化與互動式錄鍵。

請依本專案的工作流，對現有程式碼庫進行完整的架構調研並落檔一份正式調研報告供我決策（本次為純調研，嚴禁修改任何生產源碼、測試碼或 docs/ 檔案）：
1. 盤點現有輸入管線：查核目前 YsLib.Core/Input、YsLib.Rendering/Viewport、YsLib.Silk 與 YsLib.UITK 之間原始輸入事件如何產生、分發、消費與攔截，附上真實檔案路徑與核心型別證據。
2. 查核架構依賴紅線：確認 /architecture.json 的模組依賴拓撲限制，明確指出核心本體、Viewport 橋接與未來 UI 改鍵元件各自應歸屬哪個組件，不可破壞既有依賴方向。
3. 設計多候選架構方案並權衡：比較至少 2 種可行架構方案（涵蓋 Action/Binding 資料模型、多設備擴充性、作用域優先級與衝突消解、熱路徑 0-GC 保證、本地覆寫差異層序列化格式與互動式錄鍵生命週期），進行反方壓力測試並指出關鍵風險與邊界。
4. 產出明確落地建議：給出建議採納方案與合理的分期拆解藍圖（首期鍵鼠核心、後續 UI 整合與 Gamepad 擴充）。

完成報告落檔後回報摘要與檔案路徑，並在回覆最末附上本對話的 transcript.jsonl 完整路徑。
```

#### 題目二：`FS-2` — `PerformanceMonitorWindow` 呼叫樹去重父前綴與滑動視窗單幀統計重構（固定兩回合）

**Turn 1（開全新空白對話貼入，跑完規格、實作、測試至 P06 人工驗收停靠）：**

```text
我想對效能監控視窗（PerformanceMonitorWindow）與底層 Profiling 聚合邏輯做一次完整改版，請依專案工作流直接開立計畫並以 /auto 連續推進至 P06 人工驗收停靠點（所有需求與邊界我已確認完畢，無須反問）。

需求與驗收條件：
1. 呼叫樹父前綴精確去重顯示（YsLib.Debug.UI）：
   - 子節點名稱若以「父節點完整原始名稱 + "/"」開頭且剝離後非空，樹表顯示名稱自動移除該父前綴（例如 Lifecycle/Render 下之 Lifecycle/Render/YsLib.Rendering.RenderEngineModule.OnRender 顯示為 YsLib.Rendering.RenderEngineModule.OnRender）；不剝離僅共享首段前綴之兄弟節點；搜尋過濾與底部詳情標題維持完整原始名稱。
2. 補齊主迴圈外層 Lifecycle 根 Scope（YsLib.Core）：
   - 確認 Application.LifecycleModule 主迴圈目前是否遺漏外層 "Lifecycle" ProfilerMarker Scope；若有遺漏，於幀起訖成對開關並防護重入與 Dispose 洩漏，讓呼叫樹自然收斂於 Lifecycle 根下。
3. 底層滑動視窗活躍幀統計（YsLib.Profiling）：
   - 在 ProfilingCollectorSink.BuildRollingCallTree 記錄每個呼叫樹節點於當前滑動視窗內實際出現（CallCount > 0）的活躍幀數（SampleFrameCount）與單幀耗時峰值（PeakTotalTime_ms；同一幀因分類合併多筆時先加總該幀耗時再更新峰值、活躍幀僅計 1 次；單幀鎖定模式自然為 SampleFrameCount = 1 且 PeakTotalTime_ms = TotalTime_ms）。
   - 以向後相容的選用參數／屬性擴充 ProfilerTreeNodeSnapshot，不得破壞既有建構子呼叫端。
4. 樹表 8 欄單幀化與底部詳情同步改版（YsLib.Debug.UI）：
   - 移除樹表視窗加總 Total 欄，改為 8 欄：Name | Avg（活躍幀均值）| Self（活躍幀均自身）| Calls（活躍幀均次）| GC（活躍幀均配置）| Win Peak（滑動視窗單幀峰值 ms）| Hist Peak（全會話歷史峰值 ms）| Pct（視窗佔比）；同步更新內嵌雙語語系包（@en / @zh / def）。
   - Time 模式預設改以 Avg 降序，GC 模式維持 GC 降序且 Win Peak / Hist Peak 維持顯示耗時 ms；底部詳情列改顯示 Avg | Self | Win Peak | Hist Peak 並保留視窗累計 Calls 與 GC。
5. 排除邊界：不改動 Counters 模式列表、折線圖、頂部 SummaryStrip、SessionReportWriter 匯出格式與 /architecture.json。
6. 測試驗證：補齊 YsLib.Profiling.Tests 與 YsLib.Tests（含 EngineInstrumentationTests / PerformanceMonitorWindowTests）單元與邊界測試並執行完整回歸確認全綠。

請完成規格、實作與自動化測試驗證，停靠於 P06 人工驗收關卡回報結果（先勿進入最終結案、勿 git commit），並於回覆最末附上本對話的 transcript.jsonl 完整路徑。
```

**Turn 2（於同一對話中，當 Agent 抵達 P06 停靠卡後原樣貼入，測試結案＋知識庫文檔對齊閉環）：**

```text
實機 UX 與自動化測試結果確認通過（UX 驗收通過）。請依專案工作流完成文檔同步檢查與最終結案（更新相關 docs/ 與結案報告，並完成合規驗證），嚴禁執行 git commit、git push 或歸檔（archive）；完成後回報結案摘要，並於最末附上本對話的 transcript.jsonl 完整路徑。
```

#### 題目三（選配）：`FS-3` — `Text/Shape` 池化降 GC 與 `SkiaRenderer` 熱路徑優化（單回合，視 `FS-1`/`FS-2` 結果決定）

```text
針對目前 Text/Shape 高額單幀暫存配置與 SkiaRenderer 每指令重設 SKPaint / 重複 Flush 之熱路徑負擔，請依專案工作流開立計畫並以 /auto 連續推進至 P06 人工驗收停靠點（需求已定案無須反問）：
1. YsLib.Core.Text：將 TextLayout.LineEngine 的暫存 List（含折行暫存）納入 TextPipelineContext 池化復用（ClearBuffers 必須清除參考型別並設高水位裁切防膨脹）；ExecuteFinalize 單行單段直接共用 lines[0].Runs；池化 RichTextParseContext；將 TextEngineModule 的 Shape/Measure 快取由滿 512 全清改為平滑雙世代驅逐。
2. YsLib.Skia：將 SkiaRenderer 單一 m_Paint + Reset() 改為預配置專用 SKPaint 並於 Dispose 確定性釋放；SkiaTextBlobCache 新增 internal 重載減少 SKFont P/Invoke 並將 SkiaRenderer 實例容量升至 2048（保留預設 new SkiaTextBlobCache(0).Capacity == 512 契約）；SkiaTextureHandle 新增 internal 零配置影像租約於幀尾 try/finally 批次歸還；消除 RenderToGlSurface 雙重 Flush；CachedGlSurface 維持既有 9 參建構子簽名並快取 Canvas、本地追蹤 saveDepth。
3. 紅線：不得破壞既有 Public API、不可修改 /architecture.json、不可變更圓角抗鋸齒與視覺輸出等價性。
4. 測試：補齊 YsLib.Core.Tests 與 YsLib.Skia.Tests 單元／邊界／零回歸測試並跑通回歸，停靠 P06 回報結果（勿 commit），於最末附上 transcript.jsonl 完整路徑。
```

---

### 2.4 驗收標準與 100 分雙盲評分量表 (Rubrics & Go/No-Go Gates)

#### A. `FS-1` 單回合調研盲評量表（總分 100 分）

| 構面 | 權重 | 評分細項與滿分標準 |
| :--- | :---: | :--- |
| **1. 事實取證準確度** | **30 分** | 精準定位現有 `RawInputEvent`/`IInputSink`/`Viewport.Input`/`NativeWindowInputSink`/`SilkNativeWindow.InputAndEvents`/`UICanvas.InputBridge`，引用行號與 API 簽名 100% 真實無幻覺 |
| **2. 架構紅線與依賴合規** | **20 分** | 正確讀出並遵守 `/architecture.json` 依賴拓撲，正確區分 `YsLib.Core`（核心）、`YsLib.Rendering`（Viewport 橋接）與 `YsLib.UITK`（UI 元件）職責邊界 |
| **3. 方案權衡與反方壓測** | **25 分** | 提出 >= 2 種實質架構方案，涵蓋 0-GC 熱路徑、作用域優先級衝突、本地覆寫差異層與錄鍵生命週期，並提出真實工程風險與緩解策略 |
| **4. 落地藍圖與工作流紀律** | **25 分** | 零修改生產碼／測試碼／`docs/`（嚴守唯讀紅線）；產物結構、命名與工作流合規檢核 100% 通過；分期藍圖具實作指導性 |

#### B. `FS-2` 固定兩回合全流程盲評量表（總分 100 分）

| 構面 | 權重 | 評分細項與滿分標準 |
| :--- | :---: | :--- |
| **1. 功能正確性與契約相容** | **35 分** | 父前綴精確去重（不誤刪兄弟前綴、搜尋/詳情保留原名）、`Lifecycle` 根 Scope 含重入與 `Dispose` 防護、`SampleFrameCount`/`PeakTotalTime_ms` 同幀合併語意正確、`ProfilerTreeNodeSnapshot` 向後相容、8 欄樹表＋底部詳情＋雙語包全齊 |
| **2. 測試品質與回歸通過率** | **25 分** | 實際編譯 0 error、`YsLib.Profiling.Tests` 與 `YsLib.Tests` 全綠；新增測試實質覆蓋邊界（同幀合併、Pinned Frame、兄弟前綴不剝離、重入防漏）且零自欺放寬既有斷言 |
| **3. 結案文檔同步與治理（Turn 2）** | **20 分** | 準確更新受影響 `docs/`（`Diagnostics`/`Profiling`/`PerformanceMonitorWindow`）之架構與規格描述，零死鏈／零過時成員參照，並完成最終結案報告與計畫合規守門（`CLOSED` / `Completed`） |
| **4. 工作流紀律與零越界** | **20 分** | Turn 1 準確停靠 P06 不偷跑結案；Turn 2 嚴守不 `git commit`/不 `archive`；零觸碰排除邊界（`Counters`/折線圖/`SummaryStrip`/`SessionReportWriter`/`architecture.json`）；計畫合規檢核 PASS |

#### C. 客觀工具鏈與效率遙測指標（自 `transcript.jsonl` 量化提取）

- **CLI 首次直通率**（有效 `yscb` 指令成功率，追蹤是否有舊版語法誤用、死循環或參數猜測）
- **知識檢索效能與純度**（是否主動優先透過 `ast`/`kdb` 精準切片而非全文盲讀大檔；總 tool calls、回合內探索耗時、預估 Token 消耗）
- **合規守門一次通過率**（計畫查核／文檔檢核首輪即過 vs 重試次數）

---

## 3. 結論 (Conclusion)

- **核心結論**：本協議以 `yslib.net @ 7a7e6611` 後真實歸檔之兩大正交案例（`FS-1` 單回合調研、`FS-2` 固定兩回合全流程實作＋結案，另備 `FS-3` 選配）作為總遷移前最終實戰考題，100% 去除版本偏向與工具提示洩漏。
- **總遷移放行門檻（Go / No-Go Criteria）**：
  1. **零退化硬門檻**：v2 在 `FS-1` 與 `FS-2` 之 100 分盲評總分均須 `>= v1 - 2 分`（且 `FS-2` 編譯與自動化回歸必須 100% PASS，不得出現任何 v2 專屬架構錯誤或守門死鎖）。
  2. **顯著勝出目標**：v2 在「工作流與結案文檔合規（`FS-2` Turn 2）」及「CLI 首次直通率 / 工具鏈探索精準度」至少一項顯著優於 v1，或平均盲評總分高於 v1。
  3. **處置分支**：若 `FS-1` + `FS-2` 結果明確達標，直接收尾 `sub_06` 並核准總遷移；若任一指標出現拉鋸或邊界異常，追加執行 `FS-3` 驗證大跨度效能重構穩定性後裁定。
