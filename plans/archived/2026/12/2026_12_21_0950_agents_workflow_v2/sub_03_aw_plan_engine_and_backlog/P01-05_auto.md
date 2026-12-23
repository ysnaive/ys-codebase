# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_03_aw_plan_engine_and_backlog  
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
| **FR-01** | 工作流 DAG 攤平器與 `Composite@{param}` 廣播 | 實作 `workflow_dag.py`：驗證 `actions`/`composites` 鍵名禁含 `@` 且互斥；攤平嵌套複合流並以 `compile_dag` 排序與攔環；向下廣播 `@{outer_param}` 至未綁定參數之葉節點並鎖定廣播參數不被葉 `prepare` 改寫；攔截同複合內重複 `instance_id` | P0 | [P00:DR-02] |
| **FR-02** | `changelog.md` CST 帳本引擎與焦點快取 | 實作 `plan_ledger.py`：解析與無損寫回 `§1` 步階列（支援 `[ ]`/`[/]`/`[x]`/`[-]`、動態 `summary` 與 `files`）與 `§2` 倒序審計表；單一前沿不變量自動正規化手改退回；實作 `cache://agents-workflow/active_plan.json` 讀寫與 `-p` 單次覆寫 | P0 | [P00:DR-01], [P00:DR-03], [P00:DR-04] |
| **FR-03** | 三鉤子狀態機與 `plan` 全指令集 | 實作 `plan_engine.py`：`status`/`current`/`set-active`/`new`（支援 `--parent` `sub_XX` 最多兩層、`--no-active`）/`add`（尾端排隊、拒帳本撞名）/`insert`（前沿搶佔、拒帳本撞名）/`check`（別名 `verify`：前置 `[x]` 防偽重驗 + 四態晶格 `FAIL > NOT_STARTED > IN_PROGRESS > PASS` 貪婪推進增量落盤）/`override`（`--skip` `[-]` 與 `--truncate` 二元 `GATED`）/`resume`（`on_resume` 消費或 CST 恢復膠囊）/`archive`（頂層唯一子字串匹配、`GATED`、不檢 `CHANGELOG.md`、自動清焦點）/`search`/`workflow`，並廣播 `AW_STEP_PASSED_EVENT`、`AW_PLAN_COMPLETED_EVENT`、`AW_PLAN_ARCHIVED_EVENT` | P0 | [P00:DR-01], [P00:DR-03], [P00:DR-04] |
| **FR-04** | 內建雙鉤子與 9 顆 `aw.*` 通用節點 `@task` | 實作 `builtins_plan_hooks.py`：`scaffold_outputs` / `check_outputs` 通用雙鉤子，以及 `aw.discuss`（`@init` 自動配號）、`aw.revision`（`@REV-0N` 自動配號與章節追加）、`aw.handoff`（`@01` + `on_resume` 閱後即焚）、`aw.todo` 與 `aw.r01_frame`～`aw.r05_conclude`（`R{NN}_{topic}.md` 配號與 5 章節檢核），並於 `contributes/agents-workflow.json` 自我註冊 `actions` 與 `aw.research` | P0 | [P00:DR-02], [P00:DR-03] |
| **FR-05** | `roadmap` / `todo` / `queue` 儲備與排程系統 | 實作 `backlog.py`：`roadmap [list\|promote]`（物理搬移為 `roadmap.md` 預設起手 `aw.discuss`）、`todo [add\|list\|promote]`（免讀盲寫單調遞增 `TODO-XX`、`promote --slug` 開新案起手 `aw.discuss` + `aw.todo@ID`、無 `--slug` 併入活躍計畫隊尾）、選配 `queue [list\|add\|insert\|pop\|remove]`（空佇列物理零檔、取空自動刪除） | P0 | [P00:DR-05] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 複合節點存在循環依賴、未知節點名、或 `plan add` 重複同 `instance_id` | `DagCycleError` / `difflib` 提示 / 明確拒絕重複 `instance_id` |
| **EC-02** | 人類於編輯器將既有 `[x]` 手改回 `[ ]`，或後期改 `P01` 使已 `[x]` 步階防偽重驗失敗 | 自動將該步正規化為唯一前沿 `[/]` 並將其下方舊 `[x]` 退回 `[ ]` |
| **EC-03** | `plan current` 無鎖定計畫時查詢 vs. 無焦點執行 `plan check` | `plan current` 輸出 `none` (`EXIT 0`)；操作指令拒隱式執行並提示 `set-active` |
| **EC-04** | 嘗試三層子計畫嵌套、歸檔 `sub_XX` 或歧義短名、`plan override` 漏 `-m` | 一律阻斷報錯並回傳明確修正提示 |
| **EC-05** | 具有 `on_resume` 之 `aw.handoff` 過 gate 後尚未 `resume`，以及無交接檔執行 `plan resume` | 停駐於 `[/]` `(Paused)`，執行 `resume` 後閱後即焚標 `[x]`；無交接檔則萃取確定性恢復膠囊 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 隔離與靜態紀律 | 100% 透過 `ctx.vfs` 操作（零 `os.path`/`pathlib.Path`/`open`），通過 `dev check --all --strict` 與 Python 3.11 審計 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `tree_sitter_markdown` 不將 `[/]`、`[-]` 解析為 `task_checkbox`，帳本解析必須直接讀取 `changelog.md §1` 列表列（搭配 AST `fenced_code_block` 排除）；`--model` 未傳時讀取 `ctx.caller_env` 對應值或人類終端預設 `Human`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
Contributes (actions / composites)
  ├── workflow_dag.py          (compile_dag 攤平 + Composite@{param} 廣播鎖定)
  ├── plan_ledger.py           (changelog.md §1/§2 解析/正規化/寫回 + active_plan.json)
  ├── builtins_plan_hooks.py   (scaffold_outputs / check_outputs / aw.{discuss,revision,handoff,todo,r01..r05})
  ├── plan_engine.py           (plan 全指令狀態機 + 防偽重驗 + 事件廣播)
  ├── backlog.py               (roadmap / todo / queue 管理器)
  └── module_entry.py          (註冊 PlanTaskGroup / TodoTaskGroup / RoadmapTaskGroup / QueueTaskGroup / workflow CLI + hook @tasks)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/agents_workflow/workflow_dag.py` | New | 工作流節點攤平與廣播驗證器 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/plan_ledger.py` | New | `changelog.md` 讀寫器、前沿正規化與焦點快取 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/builtins_plan_hooks.py` | New | 通用雙鉤子與 9 顆 `aw.*` 生命週期鉤子 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/plan_engine.py` | New | Plan 全生命週期指令與狀態機引擎 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/backlog.py` | New | `roadmap`、`todo` 與選配 `queue` 儲備引擎 |
| `core_v2/yscb/source/agents-workflow/module_entry.py` | Modify | 掛載 Plan/Todo/Roadmap/Queue/Workflow CLI 與鉤子 `@task` |
| `core_v2/yscb/source/agents-workflow/contributes/agents-workflow.json` | Modify | 自我註冊 `aw.*` `actions` 與 `aw.research` `composites` |
| `core_v2/yscb/source/agents-workflow/tests/test_plan_engine_and_backlog.py` | New | Plan DAG、防偽重驗、handoff、`override` 與儲備完整測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `plan_engine` 呼叫內建 `agents-workflow.*` 鉤子可直接走統一派發器（與外部下游如 `agents-workflow-coding.gate_p06` 共用同一 `TaskRef` 介面），確保內建與外部節點 100% 同構零特例。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
def flatten_workflow_node(
    raw_ref: str,
    actions: Mapping[str, ActionNodeSpec],
    composites: Mapping[str, CompositeNodeSpec],
) -> tuple[FlattenedStepRef, ...]: ...

def parse_changelog_ledger(text: str) -> ParsedChangelog: ...
def render_changelog_ledger(ledger: ParsedChangelog) -> str: ...
def normalize_single_frontier(steps: Sequence[LedgerStepSnapshot]) -> tuple[LedgerStepSnapshot, ...]: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：環路拋 `DagCycleError` / `YscbError(CONFIG_INVALID)`；缺焦點、撞名、三層嵌套、歧義歸檔均拋 `YscbError(BUSINESS_FAILURE | CONFIG_INVALID)` 並附修正提示。
- **階段決策紀錄**：`[P03:DR-01]` `plan check` 遇 `FAIL` 或 `NOT_STARTED` 回傳 `exit_code() == 1`；遇 `PASS` 或 `IN_PROGRESS` 回傳 `exit_code() == 0`。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-05 皆已對齊
- [x] **邊界防護**：EC-01 ~ EC-05 皆有具體處理與測試案例
- [x] **依賴純淨**：100% 符合 NFR-01 指標約束
- **靈魂拷問與防護解法**：`plan check` 於推進過程中若前 3 關 `PASS`、第 4 關 `FAIL`，必須先將前 3 關 `[x]` 增量落盤再回 `EXIT 1`，絕不遺失已通過進度。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **微觀註解** | Plan 與 Backlog 模組 Docstrings | Modify | 完整模組與公開函式 Docstring |

- **決策定稿**：**[P04:DR-01]** 鎖定 `sub_03` 規格，待 `sub_02` 驗收後即進入實作。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `workflow_dag.py` 與 `plan_ledger.py`（DAG 攤平、帳本讀寫、單一前沿正規化、焦點快取）
- [x] **TASK-02**：實作 `builtins_plan_hooks.py`、`plan_engine.py` 與 `backlog.py`
- [x] **TASK-03**：接線 `module_entry.py` 與 `contributes/agents-workflow.json`，撰寫 `tests/test_plan_engine_and_backlog.py` 並全綠通過

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
