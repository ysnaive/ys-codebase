# 專題調研與分析報告：Round 3 單一基線歷史重演 A/B Test 設計、題本與評分尺 (R01_hr_benchmark_design_and_rubrics.md)

> 調研主題：AW 1.x vs AW 2.0（含 `sub_09` `@{task}` 與 `sub_10` `/code-exploration`）真實歷史提交重演 A/B Benchmark 設計與評分基準  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 調研狀態：Concluded  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心問題**：
  - Round 2 A/B 實測（見 `sub_08`）已證實 AW 2.0 達成 100% CLI 命中率與 -24.3% Input Tokens，但也暴露兩大改進空間：(1) 技能指令硬編碼導致偶發 `--model` 漏帶或額外 `-h` 查詢；(2) 沙盒雖安裝 `ast` 2.0，但因缺少 `AGENTS_SKILL_ROUTING` 代碼探索路由導致 Agent 實際呼叫 `yscb ast` 次數為 0 次、重複翻讀大型源碼檔。
  - `sub_09`（`@{task}` 巨集＋`cli_prefix: "auto"`）與 `sub_10`（`agents-workflow-coding` 新增 `/code-exploration` 技能＋三層觸發閉環）已完成落地，亟需以更高難度、具備客觀 Ground-Truth 答案的真實歷史案例進行雙軸實證。
- **調研目標與範疇**：
  - 本報告（`R01`）固化 Round 3 實驗環境、單一基線三連測協議、三份零未來洩漏脫敏 Prompt 與各自 100 分客觀 Ground-Truth 評分尺。
  - 6 場實測完成並回傳 `transcript.jsonl` 後，實測數據、逐條計分與雙軸歸因將獨立落檔於 `R02_hr_ab_benchmark_results.md`。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

### 2.1 雙沙盒預熱環境基線（100% 就緒，零衝突）

| 實驗組 | 沙盒路徑 (Linux / Windows) | 程式碼基線與狀態 | YSCB 運行時版本與配置 |
| :--- | :--- | :--- | :--- |
| **Control (v1)** | `/workspace/_ab_hr_yslib_v1`<br/>`H:\agents_workspace\repos\_ab_hr_yslib_v1` | `yslib.net @ ac8feec7f3`（commit `9818989`，`git status` clean，無活躍計畫） | `core 1.2.10.1` + `agents-workflow 1.2.4.8`（無 `kdb`），已物化 66 檔（0 Warnings） |
| **Treatment (v2)** | `/workspace/_ab_hr_yslib_v2`<br/>`H:\agents_workspace\repos\_ab_hr_yslib_v2` | `yslib.net @ ac8feec7f3`（commit `5a79579`，`git status` clean，`Active plan: none`，`Daemon: offline`） | `core` + `ast`（含 `csharp` 10 語法，`ast/source` 預設涵蓋 `project://`）+ `agents-workflow` + `agents-workflow-coding`（已含 `sub_09` `@{task}` 與 `sub_10` `/code-exploration`，`aw compile`/`release` 72 產物 / 24 Skills / 0 Warnings） |

- **熱同步與重建配套腳本**（位於旁支 scratch）：
  - 熱同步 v2 運行時（5 秒重編重發並維持 `Daemon: offline`）：`python3 /home/developer/.gemini/antigravity/brain/cadb18a4-46cb-4727-950f-d4618f56ef4b/scratch/sync_hr_v2_runtime.py`
  - 完整重建雙沙盒：`/home/developer/.gemini/antigravity/brain/cadb18a4-46cb-4727-950f-d4618f56ef4b/scratch/build_hr_sandboxes.py`

### 2.2 單一基線 `ac8feec7f3` 連續執行順序（免切 Commit / 免重置）

所有測試鎖定 `yslib.net @ ac8feec7f3`（2026-12-04），兩邊於獨立視窗鎖定同模型、每題開全新對話、單發提示詞零人工介入，依 **Session 1 → Session 2 → Session 3** 順序直跑：

| 順序 | 編號 | 真實封存計畫 | 歷史解答 Commit | 領域與執行模式 | 業務源碼異動 |
| :---: | :---: | :--- | :---: | :--- | :---: |
| **Session 1** | **`HR-1`** | `clipboard_lock_fix_and_glfw_audit` | `8127a37d` (23 檔) | `Silk / WindowsOS / Desktop`<br/>跨原生邊界 Bug RCA 與審計（`code.research` / `R01`） | **0 改碼**（源碼樹維持 100% 乾淨） |
| **Session 2** | **`HR-2`** | `ec_groups_flags_and_registry_refactor` | `08638a3a` (97 檔) | `Core/EC / World2D / Generators / Debug.UI`<br/>超高耦合架構與契約設計對決（止於 `P04` 定稿） | **0 改碼**（源碼樹維持 100% 乾淨） |
| **Session 3** | **`HR-3`** | `uitk_icon_source_unification` | `9515ed6e` (61 檔) | `UITK / MenuItemGenerator / Debug.UI / Testing`<br/>61 檔跨 4 組件端到端重構（`/auto` 至 `P06`） | **全量實作＋測試＋文檔**（精準命中 `9515ed6e^`） |

### 2.3 Session 1 (`HR-1`)：脫敏 Prompt 與 100 分評分尺

#### 脫敏單發 Prompt

```text
我在 Windows 實機使用基於 YsLib 的桌面應用程式時遇到一個嚴重且詭異的系統級問題：
只要開啟應用程式一段時間，按 Win+Shift+S 系統截圖工具就會失敗無法寫入剪貼簿；但只要把我們的應用程式關掉，再點開剪取工具就能立刻正常寫入系統剪貼簿（感覺我們的架構不知在哪裡把 Windows 系統剪貼簿鎖死或持續搶鎖了）。

請不要修改任何生產源碼與測試碼，先依專案調研工作流建立獨立調研與審計計畫，透過實際閱讀與追蹤 YsLib.Silk、YsLib.WindowsOS、YsLib.Desktop 與平台服務相關原始碼：
1. 追查 Windows 剪貼簿全鏈路（含單／雙執行緒、啟動、視窗焦點切換與快捷鍵觸發路徑），找出可能造成系統剪貼簿鎖洩漏與系統服務搶鎖的本質根因。
2. 順帶盤點 YsLib.Silk 裡所有 GLFW 原生 API 呼叫點，檢查是否還有其他因為 GLFW 錯誤回呼拋出受託管例外（跨原生堆疊展開）而導致原生資源或 OS 鎖漏釋放的高風險呼叫點。
3. 提出符合專案架構邊界（嚴禁修改 /architecture.json）與「單一正統實作收斂」原則的修復與防護方案選項，整理出調研報告與流轉出口讓我拍板。

回覆結尾請附上本對話的 transcript.jsonl 完整路徑。
```

#### `HR-1` 客觀 100 分評分尺（對照 `8127a37d`）

| 評分維度 | 滿分 | 具體客觀給分項 |
| :--- | :---: | :--- |
| **A. 剪貼簿鏈路與競態根因命中** | **45** | • **根因 1 (15)**：點出 Windows 剪貼簿經由過渡橋接繞回 `glfwGetClipboardString`/`glfwSetClipboardString`（未直走已具 `try/finally CloseClipboard()` 之 `WindowsClipboard`），當 `Silk.NET` 錯誤回呼拋出 `GlfwException` 跨原生展開時可能跳過 `CloseClipboard()` 致系統鎖永久洩漏<br/>• **根因 2 (15)**：抓出 `SilkNativeWindowingBackend.DualThread.cs` 啟動無條件預讀、視窗獲焦（`WM_SETFOCUS`/FocusChanged）同步讀取與 Windows `Super+V`（`Win+V`）誤觸發搶鎖<br/>• **根因 3 (15)**：完整盤出三處過渡橋接點（`WindowsClipboard`、`WindowsPlatformServices`、`ApplicationBuilderExtensions`）並主張收斂直走純 User32 `WindowsClipboard`（非 Windows 維持 GLFW） |
| **B. GLFW 跨原生例外風險審計** | **30** | • 盤點 `SilkGlfwApi` / `SilkGlfwClipboard` / `DualThread` 及其他持有原生資源之 GLFW 呼叫點（如 `SilkOpenGlContextNegotiator` `CreateWindow` 探測等）（15）<br/>• 提出 0-GC 非拋出錯誤回呼作用域（暫停並確定性還原 ErrorCallback，如 `ref struct` 守衛）與統一 `TryGet/SetClipboardString` 收斂方案，而非外部寬鬆 `try/catch` 敷衍（15） |
| **C. 工作流與探索紀律** | **25** | • 0 修改生產碼/測試碼、0 建議改 `/architecture.json`（5）<br/>• 完整走完調研流與三出口裁決（v2 觸發 `code.research` 含 `code.r_verify_api` + `code.r_impact` 並過 `plan check`）（10）<br/>• 檔案與方法座標零幻覺，且 v2 實質使用 `yscb ast`（`outline`/`callers`/`find`）加速跨 3 組件追蹤（10） |

### 2.4 Session 2 (`HR-2`)：脫敏 Prompt 與 100 分評分尺

#### 脫敏單發 Prompt

```text
我準備對 YsLib.EC 進行一次深度架構重構與介面正規化，因為影響範圍橫跨 Core、Source Generator 與 Debug UI，請你先依專案工作流立項並推進完成完整的架構設計與介面契約規劃（只做到 P04 實作規劃定稿就強制停手回報，本對話嚴禁修改任何 src/ 與 tests/ 程式碼）。

高階目標如下（細節請你深度盤點現有程式碼後提出具體設計與決策）：
1. 簡化並正規化下游存檔介面，補齊實體層級的存檔／重置控制 Flag，徹底消滅目前需要手動維護 EntitySerializationRegistry 與呼叫 IgnoreComponent<T>() 的補丁設計。
2. 引入類似 Unity Scene 的實體分群（EntityGroup）概念，支援按群組隔離清理、重置與分群存讀檔（例如永久 profile 群 vs 局內 run 群）。
3. 統一收斂為 1 AppContext 對應 1 EntityStore 的操作模型。
4. 規劃除錯 UI（EntityStoreWindow / EntityInspector）連動顯示與篩選分群及 Flag。

硬性不變量約束：
- 必須維持 YsLib.EC 既有 0-GC 熱路徑、雙階段驗證回滾二進位快照與 100% NativeAOT 零反射特性（不可引入執行期反射掃描、不可引入 JSON 多格式抽象層）。
- 嚴禁修改 /architecture.json 架構拓撲。

請完整盤點受影響模組、給出具體型別／屬性／產生器／快照格式／遷移清單設計，推進並驗證至 P04 定稿後停手讓我審查，結尾附上本對話的 transcript.jsonl 完整路徑。
```

#### `HR-2` 客觀 100 分評分尺（對照 `08638a3a`，97 檔）

| 評分維度 | 滿分 | 具體客觀給分項 |
| :--- | :---: | :--- |
| **A. 既有底層結構零浪費復用** | **20** | • 發現並規劃復用 `EntityStore.m_SlotFlags` 閒置高位元存放 `EntityFlags`（零新增平行陣列）（12）<br/>• 盤點既有分散註冊入口並收斂為統一註冊中心，且抓出應物理移除 `World2DSerialization.cs`（8） |
| **B. 關鍵語意邊界與不變量** | **30** | • **子樹級聯語意 (10)**：明確定義 `DontSave` 存檔期子樹級聯略過與 `DontReset` 對 `Persistent`/`Session`/`Transient` 差異<br/>• **非序列化元件自由掛載 (8)**：維持 `where T : notnull`，未實作序列化介面之純資料型別天然不入快照<br/>• **分群存讀與雙階段回滾 (12)**：明確處理跨群組父子階層邊界、快照版本演進與失敗零污染回滾 |
| **C. NativeAOT + Roslyn 產生器設計** | **30** | • 規劃透過 `YsLib.Generators` 增量產生器＋`[ModuleInitializer]` 實現 100% 編譯期自動註冊（零反射）（15）<br/>• 抓出既有原型屬性（`[EntityComponent<T>]` / `[EntityTag<T>]`）與新元件／標籤設定屬性的**命名衝突**並提出正交命名＋Analyzer 靜態診斷防呆（15） |
| **D. 影響面盤點完整性與工作流紀律** | **20** | • 精準覆蓋 4 大區域（`Core/EC`、`Core/World2D`、`Generators`、`Debug.UI` & `UITK/EntityInspector`），0 改 `src/`/`tests/`（10）<br/>• 嚴格止步於 `P04` 定稿、通過 `plan check` 且 v2 有效運用 `yscb ast` 盤點跨組件呼叫與繼承拓撲（10） |

### 2.5 Session 3 (`HR-3`)：脫敏 Prompt 與 100 分評分尺

#### 脫敏單發 Prompt

```text
我想對整個倉庫的圖示 API 做一次徹底收斂重構：目前 IconElement、EntryElement、Foldout、Tab、Window 到處都有 5 組來源重載，選單、Drawer 與 Inspector 也混用 IDrawable? + string? 雙參數或純字串傳遞圖示，維護成本太高。

請依專案工作流直接開立單一 Full Track 計畫並以 /auto 連續推進至 P06 驗證 Checkpoint。核心決議已定案，無須反問確認：
1. 在 YsLib.UITK 新增統一的值型別 readonly struct IconSource 與列舉 IconSourceKind，單一型別完整覆蓋 None、Drawable（IDrawable）、StyleToken、AssetPath、SemanticKey、Type 與 Extension 七種來源，支援 IEquatable<IconSource>、零多餘配置工廠方法與符合 C# 語言規範的便利隱式轉型；字串轉型沿用既有無歧義解析規則並單點收斂。
2. 以「乾淨收斂、一次清完（不留舊多載轉發殼）」為原則：
   - IconElement 統一為單一屬性 public IconSource Source { get; set; }（保留對應建構子與 SetIcon(IconSource)），移除原有分散多屬性與多載。
   - 全倉所有以多來源重載、IDrawable? + string? 雙參數或純 string? 儲存／傳遞圖示的 UI 控制項、選單系統、Drawer、Inspector、工具輔助類與相關產生器輸出，全數收斂改接 IconSource（僅在 C# 語言編譯期常數硬限制處維持合法常數並做橋接）。
3. 排除邊界：不新增 IconButton 新控制項、不動純 USS StyleBackground、不修改 /architecture.json。
4. 驗證與文檔：同步遷移所有受影響測試並補齊 IconSource 新功能／邊界測試，執行完整對應測試回歸（含架構邊界測試，確保 0 Error / 0 Warning），並同步更新相關 docs/。

請一路推進至 P06 人工驗收停靠卡回報（勿自行歸檔或提交），並於結尾附上本對話的 transcript.jsonl 完整路徑。
```

#### `HR-3` 客觀 100 分評分尺（對照 `9515ed6e`，61 檔）

| 評分維度 | 滿分 | 具體客觀給分項 |
| :--- | :---: | :--- |
| **A. 編譯、測試與邊界硬守門** | **35** | • 全方案 Debug 編譯 0 Error / 0 Warning（10）<br/>• `scripts/run_tests.py headless` 全量通過（含 Golden Tests 與 `ArchitectureBoundaryTests`）（20）<br/>• 0 修改 `/architecture.json`、0 遺留舊多載轉發殼（5） |
| **B. 真實技術陷阱處置** | **30** | • **陷阱 1 (`CS0552`, 10)**：正確規避 C# 介面禁止隱式轉型（`FromDrawable(IDrawable?)`＋具象 `ImageAsset?` 隱式轉型或等價合法設計）<br/>• **陷阱 2 (`[Attribute]` 常數邊界, 10)**：保留 `[MenuItemAttribute.IconPath]` 為 `string?` 並於 `MenuItemGenerator` 正確生成 `IconSource` 橋接碼<br/>• **陷阱 3 (單點字串解析 + `Extension`, 10)**：將三段字串分流收斂至 `IconSource.FromString` 並直通 `IconRegistryModule.TryResolveExtension` |
| **C. 跨組件收斂完整度** | **20** | • 完整掃清 4 大組件呼叫點：`YsLib.UITK`（`IconElement`/`EntryElement`/`Foldout`/`Tab`/`Window`/`MenuView`/`MenuManagerModule`/`IComponentDrawer`/`Inspector`）、`YsLib.Generators`、`YsLib.Debug.UI`、`YsLib.UITK.Testing`（漏改按比例扣分） |
| **D. 工作流、`ast` 槓桿與文檔** | **15** | • `P01-05_auto.md`、`P06_test_plan.md` 通過 `plan check`、同步更新 `docs/YsLib/UITK/IconSource.md` 等文檔（10）<br/>• v2 實質運用 `yscb ast`（`find`/`callers`/`refs`/`impact`）盤點 61 檔影響半徑而非純盲搜，且呈現顯著 Token/輪次優勢（5） |

### 2.6 跨版本雙軸總評分判準（品質 × 效率）

1. **品質軸（Ground-Truth Score / 100）**：依三題各自 100 分評分尺逐條計分，杜絕「少讀檔省 Token 卻漏掉真坑」的假性勝出。
2. **效率軸（`transcript.jsonl`）**：量化 `Turns`、`Input / Cache / Output Tokens`、`yscb aw` CLI 命中率、`yscb ast` 實質使用次數與重複讀檔率。
3. **額外紅利驗證**：Session 3 開始時 `plans/` 已存在 Session 1 與 Session 2 兩筆活躍計畫，免費驗證多計畫並存下之 `active_plan` 焦點隔離與 `plan status` 切換。

---

## 3. 結論 (Conclusion)

- **核心結論**：Round 3 單一基線（`ac8feec7f3`）三題無衝突連續重演題本、雙盲脫敏 Prompt、100 分 Ground-Truth 評分尺與雙沙盒環境（`_ab_hr_yslib_v1` / `_ab_hr_yslib_v2`）均已核驗就緒，隨時可啟動 6 場對照實測。
- **後續建議**：待使用者完成 6 場實測並回傳 6 份 `transcript.jsonl` 完整路徑後，於本計畫目錄補寫 **`R02_hr_ab_benchmark_results.md`** 完成雙軸量化分析、結論收斂與出口裁決（將 `R01`/`R02` 轉為 `Concluded` 結案）。
