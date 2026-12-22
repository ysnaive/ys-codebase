# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：AW 2.0 調研步階去數字命名、自由停靠語意標籤與 `/auto` 硬出口守門打磨  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 調研 5 步階去 `r0X` 重命名 | 全倉將 `aw.r01_frame`、`aw.r02_evidence`、`aw.r03_analyze`、`aw.r04_challenge`、`aw.r05_conclude` 重命名為 `aw.research_frame`、`aw.research_evidence`、`aw.research_analyze`、`aw.research_challenge`、`aw.research_conclude`（對應 gate 任務 `agents-workflow.check_research_{frame,evidence,analyze,challenge,conclude}`），同步更新 `aw`/`aw-coding` 的 `contributes`、程式碼、技能／參考檔、模板、測試與活規格文檔，零殘留舊 ID。 | P0 | [P00:DR-01] |
| **FR-02** | `PlanGateResult.status_label` 與 `INFO` 等級 | `GateVerdict` 維持 4 態不變；`PlanGateResult` 與 `PlanCheckOutput` 新增可選欄位 `status_label: Optional[str] = None`；`PlanGateIssue.severity` 擴充為 `Literal["FAIL", "WARN", "INFO"]`；當 `verdict == "IN_PROGRESS"` 且門禁提供 `status_label` 時，`PlanCheckOutput.render_text()` 優先以 `[<status_label>]` 作為徽章並維持 `exit_code() == 0`。 | P0 | [P00:DR-02] |
| **FR-03** | 人工簽核關卡標註 `WAITING_APPROVAL` 與 `NOT_STARTED` 前置進度 | `aw.discuss`、`aw.research_conclude` 與 `code.P06`（僅待 §3 人工簽核時）回報 `status="IN_PROGRESS", status_label="WAITING_APPROVAL"` 且核取方塊提醒使用 `severity="INFO"`；`code.P04`/`code.P05` 代理未完工項目維持 `status_label=None`（呈現 `[IN_PROGRESS]`）。`NOT_STARTED` 且帳本已有先前 `[x]` 步階時，訊息附註 `Prior X/Y step(s) passed`。 | P0 | [P00:DR-02], [P00:DR-03] |
| **FR-04** | `auto/SKILL.md` 頂層 `P06` 硬出口守門 | 於 `agents-workflow/assets/skills/auto/SKILL.md` 頂層檢核表與熔斷防線明文鎖死：未通過自動化驗證與 `@{task}("agents-workflow.plan_check")`（見 `[WAITING_APPROVAL]` 或全部通過）前，嚴禁自創「部分完成」之 P06 停靠；遇阻必須改走 `@{skill}("discuss")` 或 `@{skill}("pause")` 誠實申報阻塞。 | P0 | [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 多顆 `gates` 同時執行於同一節點，其中一顆回 `FAIL` 另一顆回 `IN_PROGRESS(status_label="WAITING_APPROVAL")` | 依 `_VERDICT_SEVERITY` 收斂為最嚴重之 `FAIL`，並忽略較輕之 `status_label`（`status_label` 僅在最終 `verdict == "IN_PROGRESS"` 時生效）。 |
| **EC-02** | 第三方下游 gate 自訂任意 `status_label`（如 `"AWAITING_CI"`） | 引擎原樣透傳並以 `[AWAITING_CI]` 渲染、`exit_code() == 0`，無需預先註冊枚舉。 |
| **EC-03** | `code.research@topic` 展平順序驗證 | `code.r_verify_api` 準確織入 `aw.research_evidence` 與 `aw.research_analyze` 之間，`code.r_impact` 準確織入 `aw.research_challenge` 與 `aw.research_conclude` 之間，總長維持 7 步。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 合規與全量回歸 | `dev check --all --strict` 5/5 PASS（0 fails / 0 warns）；`aw compile` 0 warnings；`agents-workflow`、`agents-workflow-coding`、`core`、`ast` 全量測試 `-O -B -W error::ResourceWarning` 全綠；`verify_repo_meta.py` 2/2 PASS。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`**：`core_v2/_meta/verify_repo_meta.py` 會檢查活規格文檔完整性，同步修改 `aw_plan_mechanism.md`、`aw_plan_scenarios.md`、`aw_coding.md`、`aw_module_partition.md` 後務必跑 `verify_repo_meta.py` 確認 2/2 通過。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
Downstream / Builtin check_task
  └─ PlanGateResult(status="IN_PROGRESS", status_label="WAITING_APPROVAL", issues=[INFO])
        ▼
plan_engine._evaluate_step_gates  (severity merge; preserve status_label iff worst=="IN_PROGRESS")
        ▼
PlanCheckOutput(verdict="IN_PROGRESS", status_label="WAITING_APPROVAL")
  └─ render_text() -> "[WAITING_APPROVAL] <plan>: ..." (exit_code == 0)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/sdk.py` | Modify | `PlanGateIssue.severity` 增 `"INFO"`；`PlanGateResult` 增 `status_label: Optional[str] = None` |
| `core_v2/yscb/source/agents-workflow/agents_workflow/plan_engine.py` | Modify | 透傳與渲染 `status_label`、`NOT_STARTED` 前置進度摘要、更新 `check_research_*` 路由 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/builtins_plan_hooks.py` | Modify | 重命名 `run_check_research_*`、更新 `aw.research_frame` 參照、`discuss` & `research_conclude` 帶 `status_label="WAITING_APPROVAL"` + `INFO` |
| `core_v2/yscb/source/agents-workflow/module_entry.py` | Modify | 重命名 5 支 `@task` 為 `agents-workflow.check_research_*` |
| `core_v2/yscb/source/agents-workflow/contributes/agents-workflow.json` | Modify | 重命名 `aw.research_{frame,evidence,analyze,challenge,conclude}` 與 `aw.research` chain |
| `core_v2/yscb/source/agents-workflow/assets/**` | Modify | 更新 `research/SKILL.md`、`research.md`、`RXX_research_report.tmpl.md`、`auto/SKILL.md`（頂層硬出口守門）、`discuss.md` |
| `core_v2/yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py` | Modify | `gate_p06` §3 待簽核改回報 `status_label="WAITING_APPROVAL"` + `INFO`；更新 `aw.research_frame` 參照 |
| `core_v2/yscb/source/agents-workflow-coding/contributes/agents-workflow.json` | Modify | 更新 `code.r_verify_api` / `code.r_impact` 之 `after`/`before` 錨點為 `aw.research_*` |
| `core_v2/yscb/source/agents-workflow-coding/assets/**` | Modify | 更新 `code_research_guides.md`、`code-optimizer/SKILL.md`、`test-optimizer/SKILL.md`、`code_auto_fastpath.md` |
| `core_v2/yscb/source/agents-workflow{,-coding}/tests/*.py` | Modify | 更新 `aw.research_*` 斷言，新增 `status_label`、`INFO`、`NOT_STARTED` 進度與 `auto/SKILL.md` 守門測試 |
| `core_v2/_meta/sub_module_design/agents-workflow/*.md` | Modify | 同步活規格文檔中之 `aw.research_*` 與 `status_label` 契約 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `GateVerdict` 嚴格保持 4 態純狀態機，語意停靠標籤交由 `PlanGateResult.status_label` 自由透傳，達成引擎與下游領域語意零耦合。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
@dataclass(frozen=True, slots=True)
class PlanGateIssue:
    file: str
    category: str
    message: str
    fix_hint: str
    severity: Literal["FAIL", "WARN", "INFO"] = "FAIL"
    line: Optional[int] = None

@dataclass(frozen=True, slots=True)
class PlanGateResult:
    status: GateVerdict
    summary: Optional[str] = None
    files: tuple[str, ...] = ()
    issues: tuple[PlanGateIssue, ...] = ()
    status_label: Optional[str] = None
```

- **錯誤與例外契約 (Error & Exception Contracts)**：`status_label` 若為空字串或僅空白視為 `None`；`exit_code()` 僅依 4 態 `GateVerdict` 決定，不受 `status_label` 改變。
- **階段決策紀錄**：`[P03:DR-01]` 維持所有 `PlanGateResult(...)` 既有位置／關鍵字建構呼叫完全向後相容（`status_label` 預設 `None`）。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-04 皆已於介面簽名與實作中完整對齊
- [x] **邊界防護**：EC-01 ~ EC-03 皆有具體錯誤攔截與降級策略
- [x] **依賴純淨**：100% 符合 NFR 指標約束
- **靈魂拷問與防護解法**：若多個門禁在同一步皆回 `IN_PROGRESS`，但只有其中一個帶 `status_label`（如 `"WAITING_APPROVAL"`），而另一個沒帶（代表仍有未完工項目），應該顯示哪個？解法：若同一步同時存在「未完工（`status_label is None`）」與「待簽核（`status_label` 非空）」之 `IN_PROGRESS` 門禁，應維持 `[IN_PROGRESS]`（優先催促代理先完工），唯有所有 `IN_PROGRESS` 門禁皆攜帶 `status_label` 時才呈遞該 `status_label`！

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/yscb/source/agents-workflow/assets/**` | Modify | 同步 `aw.research_*`、停靠標籤語意與 `auto/SKILL.md` 硬守門 |
| **專題手冊** | `core_v2/_meta/sub_module_design/agents-workflow/*.md` | Modify | 同步活規格 `aw.research_*` 與 `PlanGateResult.status_label` |
| **設計決策** | `N/A`（1.x `docs/` 零觸碰） | N/A | 嚴守 1.x 主線零觸碰邊界 |
| **微觀註解** | `sdk.py`、`plan_engine.py`、`builtins_plan_hooks.py`、`gates.py` | Modify | 同步更新契約與門禁 Docstrings |
| **發布日誌** | `N/A` | N/A | 依計畫 `changelog.md` 留痕 |

- **決策定稿**：**[P04:DR-01]** 同步完成 `agents-workflow`、`agents-workflow-coding` 與活規格文檔對齊。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `PlanGateResult.status_label`、`PlanGateIssue.severity="INFO"`、`PlanCheckOutput` 徽章渲染與 `NOT_STARTED` 前置進度摘要
- [x] **TASK-02**：全面重命名 5 個調研步階為 `aw.research_{frame,evidence,analyze,challenge,conclude}` 並將人工簽核關卡標註 `status_label="WAITING_APPROVAL"` + `INFO`
- [x] **TASK-03**：強化 `auto/SKILL.md` 頂層 `P06` 硬出口守門，並同步所有 `aw`/`aw-coding` 技能、參考檔、模板與活規格文檔
- [x] **TASK-04**：更新並擴充 `agents-workflow` 與 `agents-workflow-coding` 測試集驗證全數契約與邊界

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | 測試過程中發現既有潛伏缺陷兩處：(1) `run_prepare_research` 於無參數 `aw.research` 仍回傳 `resolved_param="topic"` 致首步與後 4 步實例 ID 不對稱；(2) `run_plan_override` 誤呼叫 `PlanOverrideInput` 不存在之 `effective_selector()`。已一併原地根因修復並通過回歸。 | 原地修復並補入回歸測試 |
