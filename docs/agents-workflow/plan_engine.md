---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/agents-workflow/agents_workflow/plan_engine.py"
  - "yscb/source/agents-workflow/agents_workflow/plan_ledger.py"
  - "yscb/source/agents-workflow/agents_workflow/plan_queries.py"
  - "yscb/source/agents-workflow/agents_workflow/workflow_dag.py"
  - "yscb/source/agents-workflow/agents_workflow/builtins_plan_hooks.py"
  - "yscb/source/agents-workflow/agents_workflow/markdown_verifier.py"
  - "yscb/source/agents-workflow/agents_workflow/backlog.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./reference.md"
  - "./compiler.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-30"
---

# 計畫狀態機、DAG 展平與檢核引擎內部設計 (`plan_engine`)

本文件聚焦 `agents-workflow` 計畫與儲備引擎之**內部帳本模型、DAG 展平演算法、防偽重驗與貪婪推進流程、以及 AST Markdown 檢核服務設計**；外部行為規格與 CLI 查表請參閱 [spec.md](./spec.md) 與 [reference.md](./reference.md)。

## 1. 帳本結構、單一前沿正規化與狀態分類（`plan_ledger.py`）

- **`ParsedPlanLedger` 雙向解析**：`parse_plan_ledger` 與 `render_plan_ledger` 負責 `plan.md`（頂部不可變封套、`§1 Timeline` 步階列與 `§2 Changelog` 倒序四欄表）之無損往返；表內儲存格經 `_escape_table_cell`/`_unescape_table_cell` 轉義管線符避免破表。
- **單一前沿不變量（`normalize_single_frontier`）**：掃描 `steps` 將首個非 `passed` (`[x]`) 且非 `skipped` (`[-]`) 之步階標為唯一 `active` (`[/]`)，其後未豁免步階統一收斂為 `pending` (`[ ]`)；凡經 `is_consumed_on_resume_step` 判定為已消費之 `on_resume` 步階（如已閱後即焚且 `files=()` 之 `aw.handoff`）維持 `passed`，免疫上游退回波及。
- **四態分類與本機焦點**：`classify_plan_state` 依是否存在 `active` 前沿、前沿是否屬 `on_resume` 步階、以及末步是否為 `[x] aw.close` 決定 `ACTIVE` / `PAUSED` / `IDLE` / `CLOSED`。本機焦點存於 `ACTIVE_PLAN_CACHE_URI`（`cache://agents-workflow/active_plan.json`），由 `resolve_plan_selector` 負責精確／唯一前綴匹配。

## 2. 宣告式 DAG 展平與跨模組織入（`workflow_dag.py`）

- **節點引用解析與命名互斥**：`validate_workflow_registries` 檢核 `steps` 與 `workflows` ID 均符合 `STEP_OR_WORKFLOW_ID_RE` 且命名空間互斥、無循環引用；`split_step_ref` 拆分 `<node_id>[@<param>]` 並於輸入層直接攔截使用者手填 `#key`。
- **遞迴展平與 `wires` 拓撲排序**：`flatten_workflow_node` 經 `_expand_workflow_recursive` 將巢狀工作流展平為 `FlattenedStepRef` 序列（將外層 `@param` 廣播並設 `param_locked=true` 防 `prepare` 覆寫），再由 `_apply_wires_and_compile_dag` 篩選符合 `active_scopes`（`"*"` 或命中之 `workflow_id`）的 `WireSpec`，依 `after`/`before` 錨點建構邊集合並執行 Kahn 拓撲排序，偵測環形依賴時即刻阻斷。

## 3. 防偽重驗、貪婪推進與三鉤子派發（`plan_engine.py`）

```mermaid
flowchart TD
    Start["_run_plan_check_scoped"] --> Reverify["階段 1：前置防偽重驗\n逐一重跑前沿前 [x] 步階 gates\n(跳過 [-] 與已消費 on_resume)"]
    Reverify -- "任一非 PASS" --> Rewind["退回該步為唯一 [/]\n後續重設 [ ] + 寫入 ANTI_TAMPER\n回傳 FAIL (EXIT 1)"]
    Reverify -- "全數 PASS" --> Eval["階段 2：評估當前前沿全部 gates\n依 VERDICT_SEVERITY 聚合\nFAIL > NOT_STARTED > IN_PROGRESS > PASS"]
    Eval -- "PASS + on_resume" --> Pause["停駐 PAUSED (EXIT 0)"]
    Eval -- "PASS (一般步階)" --> Advance["轉 [x] + 寫入 Changelog\n派發 AW_STEP_PASSED_EVENT\nJIT 建置新前沿 (如 aw.sub-plan)"]
    Advance -- "尚有下一前沿" --> Eval
    Advance -- "全體完結達 CLOSED" --> Done["派發 AW_PLAN_COMPLETED_EVENT\n回傳 PASS (EXIT 0)"]
    Eval -- "IN_PROGRESS / NOT_STARTED / FAIL" --> Hold["保留已過站 [x] 並輸出\nstatus_label / Fix Hint / 指引"]
```

- **無循環分層與三鉤子委派（`plan_queries.py`）**：將唯讀查詢與門禁評測原語（`active_frontier_index`、`on_resume_step_ids`、`classify_ledger_status`、`invoke_gate`、`evaluate_step_gates`、`parse_roadmap_summary`）抽取至獨立無循環層 `plan_queries.py`，徹底解開 `plan_engine`、`vscode_providers` 與 `backlog` 三方循環依賴。寫入鉤子由 `_invoke_prepare`（預設 `agents-workflow.scaffold_outputs`）與 `_invoke_on_resume` 派發，門禁鉤子由 `plan_queries.invoke_gate`（預設 `agents-workflow.check_outputs`）派發。
- **JIT 子計畫腳手架與雙向同步**：`aw.sub-plan` 於 `prepare` 階段僅分配單調 `NN` 不預建子目錄；待前沿抵達該步時由 `_ensure_frontier_scaffolded` 延遲建立 `sub_{NN}_{slug}/plan.md`。若使用者直接呼叫 `plan new --parent <top>`，則由 `_sync_parent_for_new_sub_plan` 雙向對齊父帳本並寫入 `SUB_PLAN_LINK` 審計列。
- **`--auto` 透傳與指引裁剪**：`auto` 布林旗標貫穿 `PlanPrepareRequest` / `PlanGateRequest`；`_resolve_frontier_guidance` 依 `auto=True` 優先套用 `StepSpec.auto_refs` / `auto_outputs`，並經 `_filter_live_skill_hints` 剔除已被條件編譯裁剪之技能（避免輸出死技能名稱）。
- **`Recent closed` 與封存原子回滾**：`run_plan_status` 遇 0 筆開放計畫時由 `_resolve_closed_plan_summary_rel` 解析最近結案計畫之摘要指標檔（`P07_walkthrough.md` $\to$ 末步 `.md` $\to$ `plan.md`）；`_run_plan_archive_scoped` 經 `_verify_plan_ready_for_archive` 確認母子計畫全數終局重驗通過後，由 `_resolve_archive_ym` 解析 `YYYY_MM_` 前綴或退回當下 UTC 年月，並透過 `_archive_copy_through_readonly`（複製時直接略過 `handoff.md`，確認目標 `plan.md` 落盤後才刪除來源目錄）搬移，於 `BaseException` 回滾時保護清理殘留目標並保留來源 `handoff.md`。

## 4. `AW_VERIFY_MARKDOWN_REF` 檢核引擎（`markdown_verifier.py`）

`verify_markdown_document` 作為跨模組公開服務供內建鉤子與 `agents-workflow-coding` 共用：

1. **AST 排除區間與 UTF-8 行偏移對齊**：透過 `ast` Markdown 區段查詢取得所有程式碼區塊與行內碼位元組區間（`_collect_excluded_code_spans`），並以 `splitlines(keepends=True)` 計算 `_line_byte_starts` 確保 `\r` / `\u2028` 不致錯位，避免將範例內之註解或 `[...]` 誤判為佔位符。
2. **模板結構與否定詞防誤判對齊**：`_extract_h2_sections` 與 `_extract_template_placeholders` 解析模板章節與佔位符清單；`_heading_matches` 比對語意權杖並特別排除否定詞誤配（`_NEGATION_HEADING_RE`）。章節缺漏比例 `< 50%` 標記 `QUICK_PATCH`，`>= 50%` 標記 `FULL_REWRITE`。
3. **區段切片、擴充隔離與可攜性掃描**：支援 `section_heading_prefix`（供 `P{XX}-{YY}_auto.md` 僅切檢單一 H2 子樹）與 `ignore_extra_sections=True`（僅驗檔頭與範本自身宣告之 H2 區段，使共享載體如 `revision_log.md` 上之其他模組擴充 H2 互不可見），按章節彙總 `unchecked_by_section` 與 `section_bodies`，並可選啟用本機絕對路徑可攜性警告（`_PORTABILITY_RE`）。

## 5. 內建鉤子與儲備排程（`builtins_plan_hooks.py` / `backlog.py`）

- **專用鉤子群**：20 支專用鉤子加上 2 支通用 `run_scaffold_outputs` / `run_check_outputs`，涵蓋 `aw.discuss`、`aw.revision`（`run_prepare_revision` 取帳本與 `revision_log.md` 全檔最大 `REV-NN` 共用遞增配號並插入 `§1` 尾端；`run_check_revision` 啟用 `ignore_extra_sections=True` 且區段掃描於下一條 `### [` 或 `## ` 處截斷）、`aw.handoff`（閱後即焚清空 `files=()`）、`aw.todo`、`aw.sub-plan`（2 層上限）、`aw.close`（重開自動配號 `#02`）、`aw.research`（3 步共用單檔 `R{NN}_{topic}.md`）與 `aw.batch`（`_inspect_deferred_issues_file` 解析 `DI-XX` 並核驗 `batch_summary.md` 全覆蓋）。
- **儲備子引擎（`backlog.py`）**：`roadmap` 以實體搬移避免雙份草案並阻斷保留檔名 `TODO.md`/`QUEUE.md`（新建計畫後若 `move` 失敗必回收空目錄並復原 `active_plan`，且僅刷新一次 VS Code 快照）；`todo` 以單調最大號遞增寫入避免序號回收衝突；`queue` 嚴守零足跡，取空即刪除檔案。
