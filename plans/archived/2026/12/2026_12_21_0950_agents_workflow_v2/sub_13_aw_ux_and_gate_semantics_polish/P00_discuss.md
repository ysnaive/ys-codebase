# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：AW 2.0 調研步階去數字命名、自由停靠語意標籤與 `/auto` 硬出口守門打磨  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依 `sub_11` Round 3 輕量模型實測與開發者 UX 觀察，消除調研步階 `r0X` 與落檔 `RXX` 的命名混淆，導入下游可自由提供之停靠語意標籤（`PlanGateResult.status_label` + `INFO` 等級）以釐清人工停靠 vs 未完工狀態，並強化 `auto/SKILL.md` 頂層 `P06` 硬出口守門防止輕量模型繞過 `plan check` 提早交卷。
- **核心目標**：
  1. 將 5 個調研步階全面重命名為純語意 ID：`aw.research_frame`、`aw.research_evidence`、`aw.research_analyze`、`aw.research_challenge`、`aw.research_conclude`（含對應 gate 任務 `agents-workflow.check_research_*` 與全數資產／測試／活規格同步）。
  2. 維持 `GateVerdict` 極簡 4 態不動，於 `PlanGateResult` 新增可選欄位 `status_label: Optional[str] = None`，`PlanGateIssue.severity` 放寬為 `Literal["FAIL", "WARN", "INFO"]`，並於 `PlanCheckOutput` 呈現時優先顯示該語意標籤（如 `[WAITING_APPROVAL]`）；當 `NOT_STARTED` 但帳本已有前置 `[x]` 步階時，明確顯示前置已過站進度。
  3. 內建與軟體研發之人工簽核關卡（`aw.discuss`、`aw.research_conclude`、`code.P06` §3 UX 驗收）改回報 `status="IN_PROGRESS", status_label="WAITING_APPROVAL"` 與 `severity="INFO"`，與 Agent 未完工之 `IN_PROGRESS`（無 `status_label`）徹底區分。
  4. 強化 `agents-workflow/assets/skills/auto/SKILL.md` 頂層清單與守門規則，明文規定未通過自動化測試與 `aw plan check`（抵達 `WAITING_APPROVAL`）前嚴禁宣告抵達 `P06` 停靠點，遇阻須誠實改走 `/discuss` 或 `/pause`。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 沿用既有 `GateVerdict` 4 態狀態機與 `PlanCheckOutput.render_text()` 徽章呈現機制，僅新增可選語意欄位，零破壞既有 4 態行為與下游相容性。
- **邊界排除 (Explicitly Excluded)**：
  - 嚴禁觸碰 1.x 主線與外部未提交檔；不於 `GateVerdict` 硬編碼領域特定停靠列舉。
- **架構影響範圍**：
  - `core_v2/yscb/source/agents-workflow/`（`sdk.py`, `module_entry.py`, `agents_workflow/{plan_engine,builtins_plan_hooks}.py`, `contributes/agents-workflow.json`, `assets/**`, `tests/**`）
  - `core_v2/yscb/source/agents-workflow-coding/`（`agents_workflow_coding/gates.py`, `contributes/agents-workflow.json`, `assets/**`, `tests/**`）
  - `core_v2/_meta/sub_module_design/agents-workflow/*.md`

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 調研步階採方案 A（`aw.research_*`）**：全面以 `aw.research_{frame,evidence,analyze,challenge,conclude}` 取代 `aw.r01_frame..aw.r05_conclude`，徹底解耦步階名稱與報告序號 `R{NN}_{topic}.md`。
- **[P00:DR-02] 下游自由提供停靠語意標籤（`status_label` + `INFO`）**：維持 `GateVerdict` 4 態純淨狀態機，`PlanGateResult` 新增可選 `status_label: Optional[str] = None`（及 `PlanCheckOutput.status_label`），`PlanGateIssue.severity` 支援 `"INFO"`；`aw.discuss`、`aw.research_conclude`、`code.P06` 人工簽核節點統一傳 `status_label="WAITING_APPROVAL"` 與 `severity="INFO"`。
- **[P00:DR-03] `NOT_STARTED` 前置進度摘要與 `/auto` 頂層硬守門**：帳本已有 `[x]` 前置步階時於 `NOT_STARTED` 文案明示前置通過比例（如 `Prior 4/7 step(s) passed`）；將「未過測試與 `plan check` 禁宣告抵達 P06」上提至 `auto/SKILL.md` 頂層主頁。

---

## 3. 開放議題與確認紀錄

- [x] **確認 ①**：開發者已明確確認方案 A、`status_label` 自由語意設計與 `/auto /goal` 開工授權。
