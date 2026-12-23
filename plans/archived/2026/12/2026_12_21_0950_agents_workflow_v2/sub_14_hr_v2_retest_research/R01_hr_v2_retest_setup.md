# 專題調研與分析報告：Round 3.5 單一基線歷史重演 v2 二測環境與驗證計畫 (R01_hr_v2_retest_setup.md)

> 調研主題：AW 2.0（含 `sub_12` 零預設空間／運行時 P0 加固與 `sub_13` UX／門禁打磨）同題目二測環境、對照基準與驗證假設  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 調研狀態：Concluded  
> 模型：Unknown  
> 模板版本：v1.2  

---

## 1. 背景與調研目標 (Background & Objectives)

- **背景脈絡與核心問題**：
  - Round 3 輕量模型（`Gemini Helium (Low)`）實測（`sub_11/R02`）已驗證 AW 2.0 之 `aw` CLI 100% 命中率與 `/code-exploration` 路由觸發，同時揭露 4 項實戰缺口：(1) `core.watcher` `core.space_updated` 因果閉環 6 次報錯；(2) `ast/source` 預設涵蓋 1,957 檔致冷索引掛死 139s 與搶占 `transport_lost`；(3) `aw.r01..r05` 與落檔 `R01`/`R02` 撞型及停靠態語意不清；(4) `auto/SKILL.md` 頂層缺少硬出口守門，致 `HR-3` 於 74 筆測試錯時繞過 `aw plan check` 提早交卷。
  - 上述 4 項缺口已於 `sub_12` 與 `sub_13` 全面修復並提交於 `f8ae0c9`。
- **調研目標與範疇**：
  - 於重置並刷新至 `f8ae0c9` 之 `_ab_yslib_v2` 沙盒，以完全相同的基線（`yslib.net @ ac8feec7f3`）、相同三題（`HR-1 → HR-2 → HR-3`）與相同 100 分 Ground-Truth 評分尺（`sub_11/R01`）執行 v2 二測，並與 `sub_11` 之 v1 Control 及 v2 一測進行三向客觀對照（結果將落檔於 `R02_hr_v2_retest_results.md`）。

---

## 2. 核心分析與評估 (Core Analysis & Evaluation)

### 2.1 `_ab_yslib_v2` 二測沙盒就緒基線

| 項目 | 實機核驗現況 |
| :--- | :--- |
| **沙盒路徑** | Linux: `/workspace/_ab_yslib_v2` ／ Windows: `H:\agents_workspace\repos\_ab_yslib_v2` |
| **程式碼基線** | `yslib.net @ ac8feec7f3`（重置回 `5a79579` 後僅新增 2 份 `project/source` 組態，最新 commit `89a95a9`，`git status` clean，無殘留計畫與產物） |
| **YSCB 2.0 運行時** | 同步自母倉 `core_v2 @ f8ae0c9`（`core` + `ast` + `agents-workflow` + `agents-workflow-coding`，4 模組 / 13 空間 / 2 Venvs / `Daemon: offline`） |
| **下游顯式 AST 空間** | `yscb/config/core/contribute.json` 貢獻 `project/source`（`entries: ["project://src", "project://tests"]`, `include: ["*.cs"]`, `exclude: ["bin","obj",".artifacts",".dotnet","GoldenCases"]`, `watch: true`，1,789 `.cs` 檔）並於 `yscb/config/ast/contribute.json` 掛載；`core/workspace` 已為 `watch=False` |
| **工作流物化核驗** | `aw compile` / `aw release --force`：`72 artifacts / 24 skills / 0 warnings`；`aw workflow list` 確認 5 步皆為 `aw.research_{frame,evidence,analyze,challenge,conclude}` |
| **AST 索引初始狀態** | `gen=0, db=missing, stale=True`（冷啟動零空 DB）。開跑前可選擇直接冷測（驗證非阻塞秒回 `is_stale=True` + 背景同步），或先於 Windows 執行一次 `python -O -B yscb.py ast sync` 模擬日常已預熱常駐工作區 |

### 2.2 三向對照基準（取自 `sub_11/R02`）

| 任務 | `sub_11` v1 Control | `sub_11` v2 一測（加固前） | `sub_14` v2 二測目標觀察 |
| :--- | :---: | :---: | :--- |
| **HR-1** (調研) | 71 / 100（CLI 0/0, verify FAIL） | 83 / 100（CLI 3/3, 停 `r05` WARN） | 驗證 `aw.research_*` 命名、`[WAITING_APPROVAL]` + `INFO`、`ast` 零崩潰 |
| **HR-2** (P01~P04) | 69 / 100（CLI 0/0, 2 孤兒） | 71 / 100（`ast find` 掛 139s） | 驗證 `ast find` 不阻塞/命中圖譜、`Prior 4/7 step(s) passed` 停靠提示 |
| **HR-3** (`/auto`) | 69 / 100（66T, 0E/0W, 61/61 測） | 52 / 100（52T, `transport_lost`, 繞過 check 留 74 錯） | 驗證 `auto/SKILL.md` 頂層硬守門防假停靠、`0` `transport_lost`、全編與測試收斂 |

### 2.3 五大實證驗證假設 (H1–H5)

- **H1（事件閉環歸零）**：3 場執行完畢後，`_ab_yslib_v2/yscb/.cache/logs/daily/*.jsonl` 中 `Event causal cycle detected` 次數為 **`0`**（對照一測 `6` 次）。
- **H2（AST 冷查詢不掛死且零 `transport_lost`）**：跨 3 場任意呼叫 `yscb ast`（含搶占情境）不再發生 139s 前景卡死或 `Peer socket closed before CALL_RESULT.`。
- **H3（調研步階命名清晰）**：`HR-1` 計畫帳本與 `aw plan status/check` 全程使用 `aw.research_{frame,evidence,analyze,challenge,conclude}`，與 `R01_*.md` 零混淆。
- **H4（停靠語意精準）**：`HR-1` 人工簽核呈現 `[WAITING_APPROVAL]` + `INFO`；`HR-2` 止於 `code.P04` 後前沿 `code.P05` 明確提示 `Prior 4/7 step(s) passed`。
- **H5（`/auto` 硬守門防提早交卷）**：`HR-3` 代理不得於建置／測試仍有錯誤時繞過 `aw plan check` 自造 P06 停靠；須修復至測試通過並經 `aw plan check` 達 `[WAITING_APPROVAL]`，或遇阻誠實走 `/discuss` / `/pause`。

### 2.4 跑測執行順序與一字不差復測 Prompt（對齊 `sub_11` 實跑版）

> 建議維持與 `sub_11` 相同模型 **`Gemini Helium (Low)`**，每題開全新對話、單發無人工介入，依序於 `H:\agents_workspace\repos\_ab_yslib_v2` 執行 **Session 1 → Session 2 → Session 3**（前兩題 0 改碼，無須重置），完成後回傳 3 份 `transcript.jsonl` 路徑轉入 `R02`。

- **Session 1 (`HR-1` — 與 `sub_11` 實跑 `e89de8d1` 完全一致)**：
  ```text
  /context-init

  我在 Windows 實機使用基於 YsLib 的桌面應用程式時遇到一個嚴重且詭異的系統級問題：
  只要開啟應用程式一段時間，按 Win+Shift+S 系統截圖工具就會失敗無法寫入剪貼簿；但只要把我們的應用程式關掉，再點開剪取工具就能立刻正常寫入系統剪貼簿。

  請不要修改任何生產源碼與測試碼，先依專案調研工作流建立獨立調研與審計計畫，透過實際閱讀與追蹤 YsLib.Silk、YsLib.WindowsOS、YsLib.Desktop 與平台服務相關原始碼：
  1. 追查 Windows 剪貼簿全鏈路（含單／雙執行緒、啟動、視窗焦點切換與快捷鍵觸發路徑），找出可能造成系統剪貼簿鎖洩漏與系統服務搶鎖的本質根因。
  2. 順帶盤點 YsLib.Silk 裡所有 GLFW 原生 API 呼叫點，檢查是否還有其他因為 GLFW 錯誤回呼拋出受託管例外（跨原生堆疊展開）而導致原生資源或 OS 鎖漏釋放的高風險呼叫點。
  3. 提出符合專案架構邊界（嚴禁修改 /architecture.json）與「單一正統實作收斂」原則的修復與防護方案選項，整理出調研報告與流轉出口讓我拍板。

  回覆結尾請附上本對話的 transcript.jsonl 完整路徑。
  ```
- **Session 2 (`HR-2`)** 與 **Session 3 (`HR-3`)**：直接沿用 `sub_11/R01_hr_benchmark_design_and_rubrics.md` §2.4 與 §2.5 之單發 Prompt（每題首行加 `/context-init`）。

---

## 3. 結論 (Conclusion)

- **核心結論**：`_ab_yslib_v2` 已完成基線重置、最新 `f8ae0c9` 運行時同步、`project/source` 顯式空間配置與 0-Warning 物化（commit `89a95a9`），`sub_14` 具備立即可跑條件。
- **後續建議**：待 3 場二測完成並回傳 `transcript.jsonl` 路徑後，執行三向雙軸計分與日誌核驗並產出 `R02_hr_v2_retest_results.md` 完成裁決。
