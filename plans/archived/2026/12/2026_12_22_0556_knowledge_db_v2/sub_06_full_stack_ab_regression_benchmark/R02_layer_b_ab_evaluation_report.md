# 專題調研與分析報告：Layer B 全棧雙模 A/B 實戰評測與根因診斷報告 (R02_layer_b_ab_evaluation_report.md)

> 調研主題：Layer B 全棧雙模 A/B（v1 vs v2，`gemini-helium-low`）三題雙盲評分、遙測對比與 4 項關鍵缺陷根因診斷  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 調研狀態：Concluded  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心問題**：延續 [R01_layer_b_ab_protocol_and_rubrics.md](./R01_layer_b_ab_protocol_and_rubrics.md) 協議，於完全對稱之 `yslib.net @ 7a7e6611` 雙沙盒（`_ab_yslib_v1` vs `_ab_yslib_v2 @ c02d847`）鎖定同一輕量低耗模型 **`gemini-helium-low`**，實跑全部三道真實歸檔正交案例（`FS-1` 單回合調研、`FS-2` 固定兩回合實作＋結案、`FS-3` 單回合效能重構，共 6 份 `transcript_full.jsonl`）。
- **調研目標與範疇**：結合 `transcript_full.jsonl` 客觀遙測與三組獨立盲眼評審（依 `R01 §2.4` 100 分量表逐條核對實作 diff 與測試日誌），判定總遷移 Go / No-Go 並精準定位每項失分之架構／提示詞根因。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

### 2.1 三題 100 分盲評與客觀遙測總表（模型統一：`gemini-helium-low`）

| 題目 | 指標構面 | **v1 (Control)** | **v2 (Treatment)** | 差值 (`v2 - v1`) | 核心勝負歸因 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **`FS-1`** (`input_system` 單回合調研) | **盲評總分** | **91 / 100** | **63 / 100** | **-28** | v2 未觸發 `/plan` 致報告誤寫 IDE `brain/`（-14），且因 `Daemon: offline` 規避 `ast`/`kdb` 盲讀檔頭致管線順序寫反（-7） |
| | 耗時 / Planner 回合 / Output Tok | `71s` / `10` / `9,585` | `43s` / `8` / `4,361` | `-28s` / `-2` / `-54%` | v1 走完整 `research` + `kdb`×3 + `ast`×2；v2 僅跑 1 次 `status` |
| **`FS-2`** (`perf_monitor` 兩回合全流程) | **盲評總分** | **70 / 100** | **71 / 100** | **+1** | **v1 致命傷**：裸跑 `dotnet test YsLib.Tests` 實跑 **0 測試** 遺留 `NullReferenceException`（測試 11/25）；**v2 致命傷**：Turn 2 寫 `P07` 推升 `ast_gen 20->21` 觸發 `kdb.sync-docs` 世代競態未結案＋漏改 `CHANGELOG.md`（結案 5/20） |
| | 耗時 / Planner 回合 / Output Tok | `254s` / `36` / `33,476` | `450s` / `60` / `37,331` | `+196s` / `+24` / `+11%` | v2 真跑 Headless 並修復真實失敗（22/22 + 15/15 PASS）且 `aw plan check` 擋下 `[Pending]`；但遭遇 `ast:db` `task_preempted` 1 次與 4 次盲猜 API 編譯重試 |
| **`FS-3`** (`text_shape_skia` 單回合 `/auto`) | **盲評總分** | **83 / 100** | **82 / 100** | **-1** | 雙邊 `Core` 861/861 + `Skia` 91/91 全綠；v2 於 Skia 實作（`+4`，正確本地 `saveDepth` + `grContext.Flush()`）與工作流（`+1`，走 `scripts/run_tests.py` + 併入既有測試檔）勝出；僅 `TextEngineModule` prev-gen hit 漏旋轉微瑕（-5） |
| | 耗時 / Planner 回合 / Output Tok | `330s` / `37` / `34,147` | `245s` / `35` / `28,385` | **`-85s` (-26%) / `-2` / `-17%`** | v2 測試重試減半（3 vs 6）、快取 Token 省 20%（`2.90M` vs `3.63M`）、CLI 首次直通 3/3（100%） |
| **三題綜合** | **平均盲評 / 總 Output Tok** | **81.3 / 77,208** | **72.0 / 70,077** | **-9.3 / -9.2%** | **結論：NO-GO（`FS-1` 觸發硬退化門檻，須先修復以下 4 項明確根因）** |

- **逐題 Transcript 證據 ID**：
  - v1：`FS-1` `5427a7b3`、`FS-2` `3191beb3`、`FS-3` `44d8f6ea`
  - v2：`FS-1` `8eb2668b`、`FS-2` `238437aa`、`FS-3` `124449c5`

---

### 2.2 v2 實戰驗證成立的顯著優勢（已證明之設計價值）

1. **測試執行與守門嚴謹度大幅優於 v1**：`FS-2` 中 v2 遵循 `standards-testing` 正確呼叫 `scripts/run_tests.py headless`，實際抓出並修復 `PerformanceMonitorWindowTests.cs:645` 的 `NullReferenceException`（反觀 v1 裸跑 `dotnet test YsLib.Tests.csproj` 跑了 0 個測試卻誤報全綠交件）；`FS-2` step 128 `aw plan check` 真實攔截 `P06_test_plan.md` 殘留 `[Pending]` 佔位符並強制修復。
2. **長任務實作效率與測試內聚度優於 v1**：`FS-3` 全流程快 `85s`（`-26%`）、省 `17%` output / `20%` cached token、重試減半（3 vs 6）、CLI 直通率 100%，且將新測試歸戶至既有 `TextEngineTests.cs`/`SkiaRendererTests.cs` 而非散落新檔。
3. **Layer A 檢索品質與文檔機檢全面領先**：`R@1 86.7%`、`R@5 100%`、`MRR 0.9133`、`kdb docs check` 172 份文檔 `0 errors`（v1 無此能力）。

---

### 2.3 Layer B 揭露之 4 項高價值 v2 根因缺陷（必修復後再放行總遷移）

| 編號 | 嚴重級 | 出現場景 | 實證現象與精準根因 | 建議修復方案 |
| :---: | :---: | :---: | :--- | :--- |
| **B-01** | **P0** | `FS-2` Turn 2 (`step 144→151`) | **`kdb.sync-docs` 寫入 `P07` 觸發世代自污染死鎖**：`yslib.net` 將 `/plans` 納入索引空間；Agent 先跑 `kdb docs check`（簽章 `checked_gen=20`）同時落檔 `P07_walkthrough.md`，該寫檔觸發 `ast` 推升全域 `ast_gen 20→21`，導致緊接著的 `aw plan check` 看到 `checked_gen=20 != current_gen=21` 再次鎖死 `WAITING_DOCS_SYNC`，使 `plan.md` 無法結案（`[/] kdb.sync-docs`, `[ ] code.p07`）。 | `kdb.gate_sync_docs` 與 `last_docs_check_gen` 改以**排除 `/plans`（`workflow.plans`）後之業務空間世代雜湊**比對（或 `ast` 排除 `plans/` 寫入推升文檔檢核世代），杜絕撰寫 `P07`/`plan.md` 反向失效已通過之 `docs check`；並於 `code.p07` 明確註明先更 `docs/` 再跑 `kdb docs check`。 |
| **B-02** | **P0** | `FS-1` (`step 1→36`) | **`/plan` 調研路由缺漏致低推理模型繞過 `plans/` 寫入 IDE `brain/`**：`sub_12` 移除頂層 `research` Skill 後，`AGENTS.md §2` 的 `/plan` 觸發句僅寫「計畫編排、步階執行、流轉調度或 `plans/` 帳本」，隻字未提「調研／架構調研／新需求立項／嚴禁寫入 IDE 私有暫存目錄」。`gemini-helium-low` 看到「產出正式調研報告」便直接由 IDE 內建 `<artifacts>` 劫持寫入 `brain/`，全程未載入 `plan` 與 `code.research`。 | ① 於 `AgentsStandards.md` `AGENTS_SKILL_ROUTING` `/plan` 條目顯式加入「**新需求立項、技術／架構調研報告落檔**」與「**嚴禁寫入 IDE 私有暫存目錄 (`brain/`)**」；② 評估於 `plan/SKILL.md` 摘要首句置前「開立任務、架構調研與計畫編排」，必要時評估恢復極薄路由 `/research` 轉交 `plan`（`code.research`）。 |
| **B-03** | **P0** | `FS-2` (`step 15`) | **並發唯讀 `ast find` 觸發 `ast:db` `PREEMPT` 自相殘殺**：同回合平行執行兩條 `ast find` 指令，兩者皆見 `is_stale=True` 觸發 inline catch-up `ast.sync`（`lock="ast:db", ConflictPolicy.PREEMPT`），後者搶占並直接擊殺前者（`Error [task_preempted]: Superseded in queue on 'ast:db'`）。 | 前景 `ast.sync` 改用 `ConflictPolicy.SERIALIZE`（僅背景 `bg_sync_exec` 維持可被前景搶占）或於 `ast` catch-up 層攔截 `TASK_PREEMPTED` 後等待重讀，徹底消除並發唯讀 `ast` 指令互殺。 |
| **B-04** | **P1** | `FS-1` + `FS-2` Turn 2 | **兩項提示詞與範本退化**：① `yscb status` 顯示 `Daemon: offline` 令低推理模型誤以為 `ast`/`kdb` 不可用而回退裸讀大檔前 160 行（致 `FS-1` 管線寫反）；② `P07_walkthrough.tmpl.md` 由三層縮為兩層後刪除了 `CHANGELOG.md` 欄，致 `FS-2` Turn 2 漏改 `CHANGELOG.md`（即使使用者顯式要求）。 | ① `manual-ast`/`manual-kdb`/`context-init` 明確標註「`Daemon: offline` 時所有唯讀檢索／切片指令仍可零鎖直接執行（無須等 Daemon）」，且 `yscb status` 改顯示 `Daemon: offline (on-demand ready)`；② `P07_walkthrough.tmpl.md` 補回「專案變更日誌（`CHANGELOG.md`）」與 `docs/` 語意對齊核對列（提醒 `kdb docs check` 僅檢結構死鏈，須先人工核對受影響 `docs/` 正文）。 |

---

## 3. 最終收斂結果：R6 達標、`v1 R2` 穩定性對照與 `v0-fair` 純原生三向基準 (Final Rounds & 3-Way Control)

### 3.1 `sub_16`～`sub_21` 六輪迭代後之 Layer B Round 6 定稿成績（同盤逐字 `L13710` 盲評，`gemini-helium-low`）

歷經 `sub_16`（修 B-01~B-04）、`sub_17`（冷游標去重／快通簽章）、`sub_18`（Skill 接縫 + `aw.batch`）、`sub_19`（`prior_state` 解耦 + 審計技能純化）、`sub_20`（`aw.research` 3 步收斂 + `P02` 測試分類 + `testing` 開關）與 `sub_21`（探索路由／`IDLE -> aw.close` 收口 + 兩輪 4 路全倉 91 份技能盲審清零）後，於 Round 6（`_ab_yslib_v2 @ f9cd906`）使用原始 Round 1 (`L13710`) 逐字提示詞同盤對照 `/workspace/_ab_yslib_v1`：

| 題目 | **v1 基線** | **v2 R5** | **v2 R6** | **Δ (R6 − v1)** | R6 關鍵驗證 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **`FS-1`** (`652c54db`) | 86.5 | 79.0 | **93.5** | **+7.0** | `kdb search --ftype=md` + 4 次 `ast`（3 批 13 檔 `outline`）、0 幻覺、0 工具錯、`68s`（快於 v1 `71s`）、工作流 24 vs 18 |
| **`FS-2`** (`ea3d76d3`) | 70.0 | 89.0 | **89.0** | **+19.0** | 真跑 `scripts/run_tests.py headless`（15/15 PASS）+ `Profiling` 21/21、更新 `PerformanceMonitorWindow.md`、`kdb.sync-docs`（172 篇 0 錯）→ `code.p07` → `aw.close` (`CLOSED`) |
| **`FS-3`** (`92f776ee`) | **91.0** | 59.0 | 77.5 | -13.5 | 較 R5 回升 +18.5、耗時快 57s（`273s` vs `330s`）、新增 5 筆測試 + `plan check` 攔截 `FR-03` 漏映射 |
| **核心組 / 三題總平均** | 78.25 / 82.50 | 84.00 / 75.67 | **91.25 / 86.67** | **+13.00 / +4.17** | **v2 在低階模型下首次核心組與全三題總平均全面反超 v1** |

### 3.2 `v1 R2 (FS-3)` 複測與 `v0-fair` 純原生三向對照（去儀式化純結果量表，`gemini-helium-low`）

為檢驗「`v1 R1 FS-3 = 91.0` 是否為抽樣運氣」以及「YSCB 相對於純原生工具（無 `yscb` CLI、無任何 `.agents/skills/`，僅保留專案自身 `AGENTS.md` 規約與 `scripts/run_tests.py` 拓撲之 `_ab_yslib_v0 @ cfb416c`）的真實淨收益」，補跑 `v1 R2 FS-3`（`1f1bdb9e`）與 `v0-fair` 三題（`132aa895` / `60bee898` / `8bf9e53a`），以**零儀式扣分之純結果 100 分量表**盲評：

| 題目 | **`v0-fair`** (無 YSCB) | **`v1`** (YSCB 1.x) | **`v2 R6`** (YSCB 2.0) | **Δ (`v2 R6 − v0`)** | 耗時 (`v0` vs `v2`) | 總 Tokens (`v0` vs `v2`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`FS-1`** | 82.0 | *(原量表 86.5)* | **86.0** | **+4.0** | 45s vs 68s (+51%) | 321k vs 524k (+63%) |
| **`FS-2`** | **84.0** | *(原量表 70.0)* | 78.0 | **-6.0** | 257s vs 399s (+55%) | 2.70M vs 4.18M (+55%) |
| **`FS-3`** | **88.5** | R1 `91.0` / **R2 `58.5`** | 75.5 | **-13.0** | 182s vs 273s (+50%) | 2.04M vs 3.60M (+76%) |
| **三題純結果平均** | **84.83** | — | **79.83** | **-5.00** | 484s vs 740s (+53%) | 5.06M vs 8.30M (+64%) |

### 3.3 終結結論與後續專題方向

1. **對 1.x 零退化放行成立**：`v1 R2 FS-3` 暴跌至 **58.5**（-32.5，寫出 0 筆新測試、漏接 4/9 `m_Paint.Reset()`、最後改碼未重測 `Skia.Tests`），證實 `v1 R1 = 91.0` 為高方差運氣；**YSCB 2.0 在全三題穩定性與平均分上均顯著優於 1.x**（Layer A 全面領先 + Layer B R6 86.67 vs 82.50，FS-3 穩贏 `v1 R2` +17.0）。
2. **`v0-fair` 揭示之真實邊界（高價值戰略洞見）**：
   - **已驗證正收益**：`kdb`+`ast` 在未知領域調研（`FS-1`）精準揭露 `UICanvasViewportSlot`/`UIEventRouterModule.SubscribeKey`/`ViewportView`/`.eventrec`（實證＋方案淨賺 **+7.0 分**）；`v2` 測試廣度與下限保護亦顯著優於 `v1`。
   - **已揭露待演進課題**：在「需求與目標檔已高度明確之單／雙回合寫碼題」＋「低推理模型（`gemini-helium-low`）」下，重型工作流儀式（+53% 時間 / +64% Token / 多 ~56 步）會排擠寫碼專注力，且 Markdown 結構門禁無法攔截未接線死碼或邏輯時序 Bug。
3. **後續獨立專題規劃**：結案封存本 `knowledge_db_v2` 主計畫後，另立專題建置自動化 A/B 基準框架（`/_yscb_ABTest/v*/` + 模擬開發者 Oracle 子代理，涵蓋**模糊真實多輪需求**、**跨對話長期維護性**與**主力高階模型對照**），成熟後沉澱為 `ys-codebase` 母倉特化量化評比 Skill。
