---
doc_type: "topic"
status: "active"
source_paths:
  - "yscb/source/agents-workflow/agents_workflow/plan_engine.py"
  - "yscb/source/agents-workflow/agents_workflow/plan_ledger.py"
  - "yscb/source/agents-workflow/agents_workflow/plan_groups.py"
  - "yscb/source/agents-workflow/agents_workflow/workflow_dag.py"
  - "yscb/source/agents-workflow/agents_workflow/builtins_plan_hooks.py"
  - "yscb/source/agents-workflow/agents_workflow/markdown_verifier.py"
  - "yscb/source/agents-workflow/agents_workflow/backlog.py"
  - "yscb/source/agents-workflow/sdk.py"
related_docs:
  - "./README.md"
  - "./compiler.md"
  - "./coding_pack.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-26"
---

# Axiom-0 計畫狀態機、門禁引擎與儲備排程 (`plan_engine`)

`agents-workflow` 的計畫引擎將長時程 AI Agent 任務建模為可由 CLI 機械驗證的有狀態工作流。整個子系統建立在 **Axiom-0 唯一結構不變量** 之上，並透過純宣告式 `steps` / `workflows` / `wires` 與三鉤子 `@task` 協定維持零領域偏見。

## 1. Axiom-0 不變量、實例語法與四態帳本

- **第零公理（Axiom-0）**：`Plan <=> 目錄 + plan.md`。引擎不硬編碼計畫目錄內應有哪些產物檔；子目錄唯當自身包含 `plan.md` 時才被識別為子計畫（`sub_{NN}_{slug}/`，嚴格限制最多 2 層，禁止三層嵌套）。
- **帳本格式（`plan_ledger.py`）**：`plan.md` 包含三部分——頂部不可變封套（`計畫名稱`、`建立日期`、選配 `所屬主計畫`）、`## 1. Timeline` 步階清單（`- [state] \`instance_id\` — [file](./file)`）與 `## 2. Changelog` 四欄時間倒序不可變審計表。
- **步階實例語法（`workflow_dag.py`）**：正規格式為 `<step_id>[@<param>][#<key>]`。`step_id` 與 `workflow_id` 嚴格遵循小寫 kebab-case `<namespace>.<name>` 且命名空間互斥；`@<param>` 由使用者輸入或複合流 `Workflow@{param}` 向下廣播鎖定（`param_locked=true` 時禁止 `prepare` 靜默改寫）；`#<key>` 僅能由 `prepare` 自動配號（如 `#01`、`#TODO-01`），使用者手動傳入 `#` 直接拒收。
- **單一前沿不變量與計畫四態**：
  - 步階外框狀態：`[ ]`（`pending`）、`[/]`（唯一活躍前沿 `active`）、`[x]`（`passed`）、`[-]`（人類強制豁免 `skipped`）。`normalize_single_frontier` 強制由上往下首個非 `[x]`/`[-]` 步階為唯一 `[/]`，其後未豁免步階歸為 `[ ]`（但保留已消費之 `on_resume` 步階為 `[x]`）。
  - 計畫狀態（`classify_plan_state`）：存在 `[/]` 時為 `ACTIVE`（若前沿屬 `on_resume` 步階則為 `PAUSED`）；無 `[/]` 且末步為 `[x] aw.close` 時為 `CLOSED`；無 `[/]` 但尚未封口時為 `IDLE`（可持續 `plan add` 或補掛 `aw.close`）。

```mermaid
stateDiagram-v2
    [*] --> ACTIVE: plan new / add / insert
    ACTIVE --> PAUSED: 前沿通過門禁且含 on_resume (如 aw.handoff)
    PAUSED --> ACTIVE: plan resume 消費交接並推進前沿
    ACTIVE --> IDLE: 全體已排程步階達 [x] / [-]
    IDLE --> ACTIVE: plan add <step|workflow>
    IDLE --> CLOSED: plan add aw.close + plan check 過關
    CLOSED --> ACTIVE: plan add 追加新迭代 (重開計畫)
    CLOSED --> [*]: plan archive (CONDITIONAL 封存至 workflow.archived://)
```

## 2. 防偽重驗、貪婪推進與三鉤子 `@task` 契約

每次執行 `python yscb.py aw plan check`（別名 `verify`）時，`plan_engine._run_plan_check_scoped` 執行確定性兩階段流程：

1. **前置防偽重驗（Anti-Tamper Re-verification）**：依序重跑前沿之前每一個 `[x]` 步階之 `gates`（跳過 `[-]` 與已消費 `on_resume` 步階）。任一歷史步階重驗非 `PASS` 時，立即將該步退回為唯一前沿 `[/]`、其後步階重置為 `[ ]`、於 `§2` 寫入 `ANTI_TAMPER` 審計列並回傳 `EXIT 1`。
2. **前沿貪婪推進（Greedy Frontier Cascade）**：依嚴重度晶格 `FAIL > NOT_STARTED > IN_PROGRESS > PASS` 聚合該步全部 `gates`：
   - **`PASS`**：若步階宣告 `on_resume` 則停駐 `PAUSED`（`EXIT 0`）；否則轉 `[x]`、寫入審計列、發送 `AW_STEP_PASSED_EVENT`（`aw.step_passed`），若新前沿落於 `aw.sub-plan` 則 JIT 初始化子目錄帳本，繼續往後探測。全部完結達 `CLOSED` 時發送 `AW_PLAN_COMPLETED_EVENT`（`aw.plan_completed`）。
   - **`IN_PROGRESS`**（可附下游語意標籤如 `WAITING_APPROVAL` / `WAITING_SUB_PLAN`）：平穩停駐並回傳 `EXIT 0`。
   - **`NOT_STARTED`**：若本次呼叫已推進至少 1 步，顯示 `[ADVANCE]` 與下一關指引並回傳 `EXIT 0`；若一步未進則回傳 `EXIT 1`。
   - **`FAIL`**：保留先前已增量落盤的 `[x]`，停於違規步階輸出 `Fix Hint` 並回傳 `EXIT 1`。

### 三鉤子生命週期與 `AW_VERIFY_MARKDOWN_REF`

- **`prepare`**（`PlanPrepareRequest -> PlanPrepareResult`）：於 `plan new`/`add`/`insert` 呼叫，負責配號 `instance_key`、補全 `resolved_param` 或建立初始檔；通用內建版為 `agents-workflow.scaffold_outputs`。
- **`gates`**（`PlanGateRequest -> PlanGateResult`）：純唯讀門禁，回傳四態裁決、`status_label`、`files` 與 `PlanGateIssue`；通用內建版為 `agents-workflow.check_outputs`。
- **`on_resume`**（`PlanResumeRequest -> PlanResumeResult`）：於 `plan resume` 命中 `PAUSED` 前沿時執行（如 `aw.handoff` 印出並刪除瞬態檔）；若當前非 `PAUSED`，`plan resume` 自動萃取確定性恢復膠囊（含 `plan.md` 摘要、最近討論決策與進行中清單）。
- **`AW_VERIFY_MARKDOWN_REF`**（`markdown_verifier.py`）：公開跨模組 AST 2.0 Markdown CST 檢核服務，比對 `template://*.tmpl.md` 檢核標題、殘留 HTML 註解與動態 `[...]` 佔位符（自動排除程式碼區塊與行內反引號）、防否定詞誤判之章節對齊（缺漏 `<50%` 標 `QUICK_PATCH`、`>=50%` 標 `FULL_REWRITE`）、選配 H2 前綴切片（`section_heading_prefix`）、按章節未勾選計數（`unchecked_by_section`）與本機絕對路徑可攜性警告。

## 3. `--auto` 旗標透傳與前沿指引切換

`plan new`、`plan add`、`plan insert` 與 `plan check` 皆支援 `--auto` 旗標，貫穿整條執行鏈路：

1. **DTO 透傳**：`PlanNewInput.auto`、`PlanMutateStepsInput.auto`、`PlanSelectorInput.auto` 向下傳入 `PlanPrepareRequest.auto` 與 `PlanGateRequest.auto`，使下游鉤子感知當前是否處於 `/auto` 連續巡航模式。
2. **指引與產物自動切換**：`_resolve_frontier_guidance`、`_prepare_steps_for_plan` 與 `_evaluate_step_gates` 在 `auto=True` 且 `StepSpec` 宣告了 `auto_refs` / `auto_outputs` 時，自動以精簡合併指引取代分步指引（例如 `code.p01`–`code.p04` 改投影 `P{XX}-05_auto.md` + `template://PXX-YY_auto.tmpl.md` 與 `skill://auto/references/code_auto_fastpath.md`），並以 `_filter_live_skill_hints` 過濾掉已被條件編譯裁剪之技能。

## 4. 內建領域無關步階與雙工作流（`builtins_plan_hooks.py`）

`agents-workflow` 內建 11 顆步階、2 條工作流與 20 支專用鉤子（外加 2 支通用 `scaffold_outputs`/`check_outputs`）：

| 節點 / 工作流 | 參數 (`@param`) | 核心載體與門禁行為 |
| :--- | :---: | :--- |
| **`aw.discuss`** | 可選 (`@topic`) | 預設 `param="init"` 建 `discuss_{param}.md`，驗證模板與全數清單勾選；未勾選時停駐 `WAITING_APPROVAL`。 |
| **`aw.revision`** | 可選 (`@topic`) | 自動配號 `#01`/`#02` 並於 `revision_log.md` 追加 `### [REV-NN]`；驗證非空欄位與勾選項。 |
| **`aw.handoff`** | 無 | 自動配號 `#01`/`#02` 建 `handoff.md`；過關後停駐 `PAUSED`，經 `plan resume` 呼叫 `resume_handoff` 閱後即焚並清空 `files=()`。 |
| **`aw.todo`** | 必填 (`@TODO-XX`) | 正規化 `#TODO-XX`，檢核 `workflow.roadmap://TODO.md` 中對應條目是否已勾選 `- [x]`（未勾選回 `IN_PROGRESS`）。 |
| **`aw.sub-plan`** | 必填 (`@slug`) | 嚴格 2 層嵌套上限（子計畫內禁止再加 `aw.sub-plan`）；`prepare` 分配單調 `NN` 延遲建檔，待前沿抵達時由 `_ensure_frontier_scaffolded` JIT 初始化 `sub_{NN}_{slug}/plan.md`；門禁停駐 `WAITING_SUB_PLAN` 直至子計畫達 `CLOSED`。透過 `plan new --parent <top>` 建子計畫時自動雙向同步父帳本 `SUB_PLAN_LINK`。 |
| **`aw.close`** | 無 | 0 檔結案守門：首個結案無 `#key`，重開後再次結案自動配號 `#02`/`#03`；要求前置至少 1 筆非 close 步階全數完結且無殘留 `handoff.md`。 |
| **`aw.research`** | 可選 (`@topic`) | 3 步通用調研流（`aw.research-frame` $\to$ `aw.research-analyze` $\to$ `aw.research-conclude`），共寫單一 3 節自由正文 `R{NN}_{topic}.md`（§1 問題界定、§2 探索剖析與反詰、§3 結論收斂並於未勾選確認項時停駐 `WAITING_APPROVAL`）。 |
| **`aw.batch`** | 無 | 雙錨點長任務批次流（`aw.batch-plan` $\to$ 動態 `plan insert aw.sub-plan@<slug>` $\to$ `aw.batch-review`）：`batch_blueprint.md` 須含 $\ge 1$ 筆子計畫表列與 §4 簽核；`batch_summary.md` 驗證前置 $\ge 1$ 顆 `aw.sub-plan`、若存在非空 `deferred_issues.md` 則強制 §2 覆蓋全部 `DI-XX` 延後項並取得 §4 簽核。 |

## 5. 本機焦點、`Recent closed` 指標、`override` 與 `archive`

- **本機顯式焦點（`cache://agents-workflow/active_plan.json`）**：`plan current` 永遠回傳 `EXIT 0`（未綁定輸出 `none`）。除顯式 `-p <plan>`（不改寫快取）外，操作指令嚴格讀取本機焦點、絕不盲猜目錄。
- **`aw plan status` 與 `Recent closed` 指標**：列示全部頂層計畫與 `sub_XX` 子計畫狀態框（`[ACTIVE]`、`[PAUSED]`、`[IDLE]`、`[CLOSED]`）；子計畫列以縮排樹狀符號（`├─`/`└─`）省略父計畫目錄前綴以提升可讀性，頂部 `Active plan:` 與 `PlanStatusOutput.active_plan` 仍保留完整相對路徑。當工作區**存在 0 筆開放中（非 `CLOSED`）計畫**但尚有未封存之 `CLOSED` 頂層計畫時，`PlanStatusOutput.recent_closed` 自動計算最近一筆已結案頂層計畫並解析其摘要指標檔（優先序：`P07_walkthrough.md` $\to$ 最後一筆非 `aw.close` 步階之 `.md` 產物 $\to$ `plan.md`）。
- **`plan override`（`[GATED]`）**：二元人工干預——必填 `--skip`（標記 `[-]`，可搭配 `--step` 指定實例）或 `--truncate`（截除當前前沿與後方全部尾巴步階），並強制填寫 `-m "<理由>"`（見 [DESIGN_NOTES.md](./DESIGN_NOTES.md) `DN-03`）。
- **`plan archive <selector>`（`[CONDITIONAL]`）**：僅接受頂層計畫選擇器（指涉子計畫直接拒絕）；強制確認母計畫與全部 `sub_XX` 子計畫均為 `CLOSED` 且通過終局防偽重驗，清理殘留 `handoff.md`、寫入 `ARCHIVE` 審計列，經 `write_bytes_through_readonly` 搬移至 `workflow.archived://<plan_rel>`（失敗時自動清理殘留目標），若焦點指向該案或其子計畫則清空為 `none` 並發送 `AW_PLAN_ARCHIVED_EVENT`。
- **`plan search <query>`（`[SAFE]`）**：支援跨活躍與封存計畫（含平鋪與歷史 `YYYY/MM` 目錄）全文檢索與 `--dr` 決策紀錄過濾。

## 6. 儲備與排程子引擎（`backlog.py`）

- **`roadmap`**（`workflow.roadmap://*.md`）：`roadmap list` 解析提案標題／狀態／日期；`roadmap promote <topic>` 將提案實體搬移為計畫內 `roadmap.md`（預設建新計畫掛載 `aw.discuss`，傳 `-p <plan>` 則附加至既有計畫；拒收保留名 `TODO.md`/`QUEUE.md`）。
- **`todo`**（`workflow.roadmap://TODO.md`）：`todo add` 免讀盲寫追加單調遞增 `TODO-XX`（支援 `--tag`）；`todo list` 過濾未完成項（`-a` 含已完成）；`todo promote <ids...>` 拒收已勾選 `[x]` 項，傳 `--slug` 建新案掛載 `aw.discuss` + `aw.todo@TODO-XX`，省略則排入當前活躍（或 `-p`）計畫尾端。
- **`queue`**（`workflow.roadmap://QUEUE.md`）：**零足跡選配有序佇列**（`list` 不建檔、`add` 排隊尾、`insert [--index N]` 預設插第 1 位、`pop` 取隊首、`remove <index>` 刪指定項），當佇列取空時自動物理刪除 `QUEUE.md`。
