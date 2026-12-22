# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Round 3.5 單一基線歷史重演 v2 二測驗證（`sub_12` + `sub_13` 加固後同題復測）  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Bug Fix  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於 `sub_11`～`sub_13` 結案提交（`f8ae0c9`）後，開啟 `sub_14` 延續 `sub_11` 題本與評分尺，於重置並更新至最新 2.0 運行時之 `_ab_yslib_v2` 沙盒執行 v2 同題目二測（`HR-1` → `HR-2` → `HR-3`），實證檢驗 `sub_12` 與 `sub_13` 修復成效。
- **核心目標**：
  1. **`R01`（二測環境基線、驗證假設與跑測指南）**：將重置後 `_ab_yslib_v2`（含 `f8ae0c9` 運行時、`project/source` 顯式空間貢獻與最新 `aw release` 產物）、對照基準表（`sub_11` v1 Control 與 v2 一測）及 5 項具體驗證假設（H1–H5）落檔於 `R01_hr_v2_retest_setup.md`。
  2. **`R02`（二測結果與三向對照分析）**：待開發者回傳 3 場新 `transcript.jsonl` 後，依 `sub_11/R01` 完全相同之 100 分 Ground-Truth 評分尺完成 `v1` vs `v2 一測` vs `v2 二測` 三向對照與出口裁決，落檔於 `R02_hr_v2_retest_results.md`。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 100% 沿用 `sub_11_hr_ab_benchmark_research/R01_hr_benchmark_design_and_rubrics.md` 之三份脫敏單發 Prompt、100 分 Ground-Truth 評分尺與 `yslib.net @ ac8feec7f3` 單一基線，並復用 `sub_11` 數據剖析腳本與對照基線。
- **邊界排除 (Explicitly Excluded)**：
  - 本調研計畫不重跑 v1 Control（直接沿用 `sub_11/R02` 已鎖定之 v1 實測基準），不修改任何 1.x 主線或 `core_v2/` 源碼。
  - `_ab_yslib_v2` 維持不安裝 `knowledge-db`，純聚焦 `core` + `ast` + `agents-workflow` + `agents-workflow-coding` 實戰表現。
- **架構影響範圍**：
  - `plans/2026_12_21_0950_agents_workflow_v2/sub_14_hr_v2_retest_research/`（`P00_discuss.md`、`R01_hr_v2_retest_setup.md`、待補 `R02_hr_v2_retest_results.md`、`changelog.md`）
  - 隔離實測沙盒：`/workspace/_ab_yslib_v2`

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 同題同尺三向對照**：鎖定與 `sub_11` 完全相同之基線 `yslib.net @ ac8feec7f3`、同順序 `HR-1 → HR-2 → HR-3`、同三份 Prompt 與同 100 分 Ground-Truth 尺，將 v2 二測與 `sub_11` 的 v1 Control 及 v2 一測並列三向比對（建議維持同輕量模型 `Gemini Helium (Low)` 以保持單一變因控制）。
- **[P00:DR-02] 驗證 `sub_12` + `sub_13` 五大假設 (H1–H5)**：
  - **H1 (`core.watcher`)**：`daily/*.jsonl` 中 `Event causal cycle detected` 錯誤次數自 6 次歸零（`0` 次）。
  - **H2 (`ast` 冷啟動與搶占)**：前景 `ast find` 絕不再卡死 139s 或觸發 `transport_lost`；大倉空庫秒回 `is_stale=True`（或預熱 `ast sync` 後直接秒查命中圖譜）。
  - **H3 (`aw.research_*` 命名)**：`HR-1` 步階全面呈現 `aw.research_{frame,evidence,analyze,challenge,conclude}`，與落檔 `R01` 零混淆。
  - **H4 (`status_label` 與停靠體感)**：`HR-1` 終點明確呈現 `[WAITING_APPROVAL]` + `INFO`；`HR-2` 止於 `code.P04` 後 `code.P05` 明確呈現 `Prior 4/7 step(s) passed`。
  - **H5 (`/auto` `P06` 硬出口守門)**：`HR-3` 強化版 `auto/SKILL.md` 阻止輕量模型於編譯失敗時繞過 `aw plan check` 自造假 P06 停靠。

---

- **[P00:DR-03] 出口 ① 原地升級實作範疇**：開發者拍板出口 ① 直接於 `sub_14` 原地升級實作，一次收斂 `R02` 揪出的兩項最後一哩缺口：(1) `ast` 背景同步（`ast.bg_sync`）改採無鎖（`lock=None`）空間過濾＋模組內單飛合併（`_bg_sync_active` / `_bg_sync_pending`）委派至內部 `ast.bg_sync_exec`（`lock="ast:db", PREEMPT`），根絕無關空間（如 `agents-workflow/plans`）跨空間誤搶占與同空間連續編輯自相搶占活鎖，同時保留前景 `ast.sync` / `ast.clean` 正常搶占能力；(2) 於 `agents-workflow` (`auto/SKILL.md`) 與 `agents-workflow-coding` (`code_auto_fastpath.md`) 頂層檢核表與實作期明文強制「修改 `tests/` 或執行測試指令前必讀 `@{skill}("testing-sop")`（嚴禁猜測測試指令或以空跑 0 測試代替真實回歸）」。

## 3. 開放議題與確認紀錄

- [x] **確認 ①**：延續 `sub_11` 題本與評分尺立項 `sub_14_hr_v2_retest_research`，聚焦 v2 二測驗證。
- [x] **確認 ②**：`_ab_yslib_v2` 沙盒重置回 `yslib.net @ ac8feec7f3` 並同步至 `core_v2` `f8ae0c9`（含下游顯式 `project/source` 空間配置）後完成 3 場實測並產出 `R02`。
- [x] **確認 ③**：開發者拍板出口 ① 原地升級 `sub_14` 修復上述兩項最後一哩缺口。
