---
doc_type: "coding.design"
status: "active"
source_paths:
  - "yscb/source/agents-workflow-coding/module_entry.py"
  - "yscb/source/agents-workflow-coding/sdk.py"
  - "yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py"
  - "yscb/source/agents-workflow-coding/agents_workflow_coding/doc_checkers.py"
  - "yscb/source/agents-workflow-coding/contributes/agents-workflow.json"
  - "yscb/source/agents-workflow-coding/contributes/knowledge-db.json"
related_docs:
  - "./README.md"
  - "./coding_pack_spec.md"
  - "./reference.md"
  - "./plan_engine.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-30"
---

# `agents-workflow-coding` 內部設計與門禁實作 (`coding_pack`)

本文件說明 `agents-workflow-coding` 軟體研發能力包之**純 SDK 隔離架構、雙模載體解析演算法、11 支門禁實作機制與 `check_coding_docs` 檢測器內部設計**；外部可觀測規格與查表請參閱 [coding_pack_spec.md](./coding_pack_spec.md) 與 [reference.md](./reference.md)。

## 1. 純 SDK 邊界與跨模組資產掛載拓撲

- **零內部耦合隔離**：`module_entry.py`、`gates.py` 與 `doc_checkers.py` 僅匯入 `core.surface.sdk`、`yscb.agents_workflow.sdk`、`yscb.agents_workflow_coding.sdk` 與 `yscb.knowledge_db.sdk`，**完全不匯入** `agents_workflow.*` 或 `knowledge_db.*` 實作套件；Markdown CST 檢核一律經 `ctx.call(AW_VERIFY_MARKDOWN_REF, ...)` 跨模組委派。
- **跨模組掛載機制**：除自有 7 顆技能、1 份規範與 13 份模板外，`contributes/agents-workflow.json` 透過 `skills.<target>.references` 將 12 份單階段／委派指引掛載至基座 `plan`、將 `code_auto_fastpath.md` 掛載至 `auto`、將 `coding-docs.md` 掛載至 `knowledge-db` 擁有之 `standards-docs`，並向基座 10 處插槽（如 `AGENTS_SKILL_ROUTING`、`PLAN_SELECTION_HINTS`、`STANDARDS_DOCS_DOMAIN_GUIDES`）注入條件編譯條文。

## 2. 雙模載體定位器（`_resolve_phase_carrier`）

`code.p01`–`code.p05` 共用純唯讀載體解析器 `_resolve_phase_carrier(ctx, plan_dir, phase_num)`，支援分檔與 `/auto` 合併檔混用並杜絕裂腦：

```mermaid
flowchart TD
    Scan["掃描 plan_dir 根目錄 .md 檔"]
    Split["匹配獨立分檔\n^P0{N}_.+\\.md$ (排除 _auto.md)"]
    Auto["匹配合併檔 _AUTO_CARRIER_RE\n^P(\\d{2})-(\\d{2})_auto\\.md$"]
    Range{"檢核 01 <= XX < YY <= 05"}
    Invalid["回傳 FAIL (INVALID_CARRIER)"]
    Count{"統計覆蓋階段 N 之候選數"}
    Zero["回傳 NOT_STARTED"]
    Multi["回傳 FAIL (CONFLICT)"]
    One["唯一命中 -> 呼叫 _verify_phase_carrier\n分檔用 _SPLIT_TEMPLATES[N]\n合併檔用 PXX-YY_auto.tmpl.md + section_heading_prefix='{N}.'"]

    Scan --> Split --> Count
    Scan --> Auto --> Range
    Range -- "否" --> Invalid
    Range -- "是 (且 XX <= N <= YY)" --> Count
    Count -- "0" --> Zero
    Count -- ">= 2" --> Multi
    Count -- "1" --> One
```

## 3. 11 支門禁實作重點（`gates.py`）

- **`code.p01`–`code.p05`（`run_gate_p01`–`run_gate_p05`）**：
  - 統一由 `_verify_phase_carrier` 委派 `AW_VERIFY_MARKDOWN_REF`。
  - `run_gate_p01` 呼叫 SDK 純函式 `extract_active_requirement_ids`（先剝除 fenced code、HTML 註解、刪除線與行內碼再提取 `FR`/`EC`/`NFR`）。
  - `run_gate_p04` 透過 `_is_testing_enabled` 讀取 `AwCodingConfig.testing`；在 `"on"` 下以 `_extract_p01_text` 跨分檔或合併檔提取需求 ID 集合並與 `P06_test_plan.md` 比對差集。
  - `run_gate_p05` 透過 `_check_backprop_deviations` 掃描含 `Major`/`Critical` 之偏差列，要求同行明示 `已回寫`。
- **`code.p06` 與 `code.p07`（`run_gate_p06` / `run_gate_p07`）**：
  - `_verify_p06_sec2_execution_log` 先以 SDK 共享函式 `strip_fenced_code_blocks`（經 `_strip_fences_and_comments`）過濾範例程式碼區塊與註解，再驗證 `§2` 表格每一筆實測列皆具通過標記且零未決中英失敗／待執行標記（`Pending`/`Failed`/`Error`/`失敗`/`未通過`/`待執行`/`進行中`/`錯誤`）。
  - 追溯來源自動分流：檢視 `req.ledger_steps`，若無 `code.p01` 且存在 `code.iterate-dev` 則自 `revision_log.md` `§1` 以 `_extract_active_rev_ids` 擷取並扣除 `_claimed_single_rev_ids`（帳本中綁定 `revision_log.md` 之單筆 `#XX` 步階編號）對帳 `REV-XX`；否則對帳 `P01` 需求 ID。
  - `§3` 簽核先經 `_strip_fences_and_comments` 過濾圍欄程式碼區塊與註解，再逐行比對 `_CHECKED_UX_VERDICT_RE`，要求勾選列明示 `[測試通過]` 或 `[跳過/免測]`（或英文 `[PASSED]`/`[SKIPPED/WAIVED]`，且在 `testing="off"` 下仍完整執行）。
- **`code.iterate-dev`（`run_prepare_iterate_dev` / `run_gate_iterate_dev`）**：`run_prepare_iterate_dev` 於既有 `revision_log.md` 上執行原地無痛升級（保留既有 `§1` 紀錄並於前後補齊 `§0`/`§2`）；`run_gate_iterate_dev` 啟用 `ignore_extra_sections=True`，由 `_verify_iterate_rev_sections` 排除 `_claimed_single_rev_ids` 後檢核至少一節迭代自有非空 `### [REV-XX]` 區塊，再經 `_strip_fences_and_comments` 過濾圍欄後以 `§2` 勾選狀態區分 `WAITING_APPROVAL` 與 `PASS`。
- **`code.perf-loop` 三門禁（`run_gate_perf_preflight` / `run_gate_perf_run` / `run_gate_perf_review`）**：
  - **互斥二元簽核引擎**：`preflight`（`[授權啟動]` vs `[自檢未過／中止]`）與 `review`（`[驗收通過]` vs `[退回重修]`）共用 `_evaluate_dual_verdict_checked_errors` 與 `_finalize_dual_verdict_signoff`，同時攔截雙勾衝突與誤勾無效列。
  - **`experiment_log.md` 與 `deferred_audit.md` 雙載體**：`run_gate_perf_run` 以 `_has_perf_experiment_row` 驗證實證表或全數 Exit B 分流宣告，並以 `_find_h2_section_span` + `_PERF_PENDING_STOP_RE` 判斷 `§3` 停機宣告是否填妥。
  - **暫態錨點殘留與回歸精準辨識**：`run_gate_perf_review` 優先執行 `_find_residual_temp_loop_goal_files` 掃描 `_PERF_HOST_ENTRY_CANDIDATES`（`AGENTS.md`、`CLAUDE.md`、`GEMINI.md`）防殘留 `_PERF_TEMP_GOAL_MARKER`（`YSCB_TEMP_LOOP_GOAL`）；`_verify_perf_review_sec1` 透過 `_PERF_ZERO_FAIL_RE` 與 `_PERF_NONZERO_FAIL_RE` 精準區分 `0 failed`（合法通過輸出）與真實失敗標記。

## 4. `check_coding_docs` 純字串路徑檢測器（`doc_checkers.py`）

- **零鎖重入安全（`lock=None`）**：`module_entry.py` 將 `check_coding_docs` 宣告為 `lock=None`，使其於 `kdb docs check` 持鎖期間經 `ctx.call` 同步調用時不觸發鎖重入競爭；且檢核邏輯不依賴 `testing` 開關，於 `testing="off"` 下照常啟用。
- **無 `posixpath` 隔離實作**：為遵循 `Dev 2.0` 靜態隔離準則，檢測器以純字串分段函式 `_norm_posix_segments`、`_normalize_rel_path`、`_strip_docs_root` 與 `_resolve_related_doc_path` 解算相對 `related_docs` 與 `project://` 路徑（自動剝除 `#anchor` 並忽略外部 URI），於單次線性掃描內比對 `active_spec_paths` 集合，產出精確 `DocValidationIssue`（`rule_id="coding.missing_spec"`）。
