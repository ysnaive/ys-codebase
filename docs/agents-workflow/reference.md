---
doc_type: "coding.reference"
status: "active"
source_paths:
  - "yscb/source/agents-workflow/sdk.py"
  - "yscb/source/agents-workflow/module_entry.py"
  - "yscb/source/agents-workflow/agents_workflow/_cli_dtos.py"
  - "yscb/source/agents-workflow/agents_workflow/plan_groups.py"
  - "yscb/source/agents-workflow/contributes/agents-workflow.json"
  - "yscb/source/agents-workflow/contributes/core.json"
  - "yscb/source/agents-workflow/contributes/vscode-support.json"
  - "yscb/source/agents-workflow/locales/definition.json"
  - "yscb/source/agents-workflow-coding/sdk.py"
  - "yscb/source/agents-workflow-coding/module_entry.py"
  - "yscb/source/agents-workflow-coding/contributes/agents-workflow.json"
  - "yscb/source/agents-workflow-coding/contributes/knowledge-db.json"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./coding_pack_spec.md"
  - "./compiler.md"
  - "./plan_engine.md"
  - "./coding_pack.md"
last_updated: "2026-12-30"
---

# `agents-workflow` 與 `agents-workflow-coding` 精確參考手冊 (`reference`)

本文件集中提供雙套件之 CLI 指令表、組態 Schema、語意 URI、10 擴充點、12 巨集、7 方言鍵、4 宿主目標、15+14 插槽、11 門禁與公開 SDK 查表索引。

## 1. CLI 指令與安全分級矩陣（`python yscb.py aw ...`）

| 指令與關鍵參數 | 安全分級 | 說明 |
| :--- | :---: | :--- |
| `aw compile [--target <id>]` | `SAFE` | 純記憶體雙階段編譯乾跑與靜態門禁檢核 |
| `aw release [-f\|--force] [--dry-run]` | `SAFE` | 持 `agents-workflow:release` 鎖執行三層差量物化發布 |
| `aw list [skills\|standards\|templates\|slots\|macros\|targets]` | `SAFE` | 檢視工作區彙整之各類註冊資產 |
| `aw target list` | `SAFE` | 列出已註冊與活躍投影宿主目標（標註 `[ORPHAN]`） |
| `aw target add\|remove\|set <targets...> [--project]` | `CONDITIONAL` | 更新活躍宿主目標（預設寫 `config.local.json`）並差量物化 |
| `aw workflow list` / `aw workflow show <node>` | `SAFE` | 列出已註冊工作流／步階／織入規則，或預覽展平 DAG |
| `aw plan status` / `aw plan current` / `aw plan set-active <plan\|none>` | `SAFE` | 看板總覽（含 `Recent closed`）、本機焦點查詢與切換 |
| `aw plan new <slug> [-s <ref>...] [--parent <top>] [--no-active] [--model <M>] [--auto]` | `SAFE` | 建立頂層或 `sub_XX` 子計畫並初始化帳本 |
| `aw plan add\|insert <nodes...> [-p <plan>] [--model <M>] [--auto]` | `SAFE` | 於尾端追加或前沿前插入展平工作流節點 |
| `aw plan check [plan] [-p <plan>] [--model <M>] [--auto]` *(別名 `verify`)* | `SAFE` | 防偽重驗 `[x]` 步階並貪婪推進前沿門禁 |
| `aw plan resume [plan] [-p <plan>] [--model <M>]` | `SAFE` | 消費 `PAUSED` `on_resume` 步階或萃取恢復膠囊 |
| `aw plan search <query> [--include-archived\|--no-include-archived] [--dr] [--plan <subpath>] [--limit N]` | `SAFE` | 檢索活躍與封存計畫內容或 `DR-XX` 決策紀錄（預設含封存、`--limit 50`） |
| `aw plan archive [plan] [--model <M>]` | `CONDITIONAL` | 驗證母計畫與全體 `sub_XX` 達 `CLOSED` 後按年月（`YYYY_MM_` 前綴或當下 UTC 年月）搬入 `aw.archived://<YYYY>/<MM>/<plan_rel>` |
| `aw plan override (--skip [--step <id>] \| --truncate) -m <reason> [-p <plan>] [--model <M>]` | `GATED` | 人工強制標記 `[-]` 或截尾（須當輪授權與理由） |
| `aw roadmap list` / `aw roadmap promote <topic> [--slug <s>] [-p <plan>] [-s <ref>...] [--no-active] [--model <M>]` | `SAFE` | 列示或實體搬移長期路線圖提案入計畫 |
| `aw todo add <text> [--tag <t>]` / `list [-a] [--tag <t>]` / `promote <ids...> [--slug <s>] [-p <plan>] [--no-active] [--model <M>]` | `SAFE` | 單調 `TODO-XX` 待辦追加、查詢與晉升 |
| `aw queue list\|add <entry>\|insert <entry> [--index N]\|pop\|remove <index>` | `SAFE` | 零足跡選配有序佇列（取空自動刪 `QUEUE.md`） |
| *(SDK-only)* `agents-workflow.vscode_plans_view` | `SAFE` | 建構唯讀 `Workflow & Plans` 儀表板與文件結構樹（含右鍵動作與離線快照 `cache://agents-workflow/vscode_plans_view.json`） |
| *(SDK-only)* `agents-workflow.vscode_plan_diagnostics` | `SAFE` | 純唯讀評測 Active Plan 單一前沿步階並回報 VS Code Problems 診斷 |
| *(SDK-only)* `agents-workflow.health_check` | `SAFE` | 註冊至 `core` `health_checks` 擴充點之純唯讀發布新鮮度與最近自動同步狀態探針 |

## 2. 組態契約、原生 URI Scheme 與納管空間

### 組態 DTO（`AwConfig` / `AwPathsConfig` / `AwCodingConfig`）

| 模組與鍵名 | 型別 / 合法值 | 預設值 | 說明 |
| :--- | :--- | :--- | :--- |
| `agents-workflow.release_targets` | `tuple[str, ...]` | `("antigravity",)` | 活躍投影宿主目標清單（可於 `config.local.json` 覆寫） |
| `agents-workflow.auto_sync` | `bool` | `true` | 是否於工作區重載或組態變更事件時自動差量重釋出（失敗寫入 `cache://agents-workflow/last_release_status.json` 並拋錯） |
| `agents-workflow.language` | `str` | `"auto"` | 編譯語系代碼或 `"auto"`（自動繼承 `core.locale` 並展開 BCP-47 回退鏈，恆以 `"en"` 結尾） |
| `agents-workflow.skill_prefix` / `skill_postfix` | `str` | `""` / `""` | 投影技能名稱前後綴（小寫 kebab-case） |
| `agents-workflow.enable_entry_projection` | `bool` | `true` | 是否啟用 Tier 1 宿主入口託管區塊投影 |
| `agents-workflow.cli_prefix` | `str` | `"auto"` | `@{task}` 解析之 CLI 啟動前綴 |
| `agents-workflow.paths.{plans,archived,roadmap}` | `SemanticUri` | `project://plans{,/archived,/roadmap}` | 綁定 `aw.plans://`、`aw.archived://`、`aw.roadmap://` |
| `agents-workflow-coding.subagents` | `"off" \| "manual" \| "auto"` | `"auto"` | 軟體研發子代理委派三態開關（支援個人層 `--local` 覆寫） |
| `agents-workflow-coding.testing` | `"on" \| "off"` | `"on"` | 自動化測試架構雙態開關（團隊層設定） |

### 原生 URI Scheme 與納管空間（`agents-workflow/contributes/core.json`）

- **靜態單例 URI**：`aw.standard://` $\to$ `storage.local://@/published/standards`、`aw.template://` $\to$ `storage.local://@/published/templates`。
- **組態綁定 URI**：`aw.plans://`、`aw.archived://`、`aw.roadmap://`（對應 `AwPathsConfig`）。
- **納管空間**：靜態空間 `agents-workflow/plans`（納入 `ast` 與 `knowledge-db` 索引）；動態空間 `agents-workflow/readonly` 與 `agents-workflow/gitignore`（由 `releaser` 同步）。

## 3. 10 個公開擴充點（`AW_ALL_EXTENSION_POINTS`）

| 分層 | 擴充點名稱 | Payload 型別 | 合併策略 | 用途 |
| :--- | :--- | :--- | :---: | :--- |
| **打包層 (7)** | `skills` | `dict[str, SkillSpec]` | `MERGE` | 四元素技能與跨模組 `references`/`scripts`/`assets` 掛載（`trigger` 採 1:1 映射：`passive` Track A `≤ 300c`、`hybrid` 明確請求 B-Assist `≤ 180c`、`explicit` 硬鎖 B-Strict `≤ 100c`） |
| | `standards` | `dict[str, AssetSpec]` | `MERGE` | `aw.standard://` 工作區單例規範 |
| | `templates` | `dict[str, AssetSpec]` | `MERGE` | `aw.template://` 工作區單例模板 |
| | `tokens` | `dict[str, TokenSpec]` | `MERGE` | Stage 1 具名靜態插槽錨點 |
| | `inserts` | `tuple[InsertSpec, ...]` | `EXTEND` | Stage 1 插槽注入（`above`/`replace`/`below`，`uri` 與 `const` 互斥） |
| | `macros` | `dict[str, MacroSpec]` | `MERGE` | 自貢獻與下游擴充編譯期巨集 |
| | `targets` | `dict[str, TargetSpec]` | `MERGE` | 多宿主投影目標（`dialect`、`skills_dir`、`supports_disable_model_invocation`、`entries`） |
| **計畫層 (3)** | `steps` | `dict[str, StepSpec]` | `MERGE` | 純宣告式步階（`refs`/`outputs`/`auto_refs`/`auto_outputs`/`prepare`/`gates`/`on_resume`） |
| | `workflows` | `dict[str, WorkflowSpec]` | `MERGE` | 有序工作流容器（`chain` 可巢狀引用步階與子工作流） |
| | `wires` | `tuple[WireSpec, ...]` | `EXTEND` | 拓撲織入規則（`step`、`after`、`before`、`scope`） |

## 4. 12 顆內建巨集、7 組方言鍵與 4 個內建宿主目標

### 12 顆自貢獻巨集（`agents-workflow/contributes/agents-workflow.json`）

| 巨集 | 類型 / 階段 | `parse_inner` | 參數簽章 | 綁定 `@task` |
| :--- | :---: | :---: | :--- | :--- |
| `ignore` | `span` / `stage1` | `false` | `()` | `agents-workflow.macro_ignore` |
| `slot` | `call` / `stage1` | - | `(token: str)` | `agents-workflow.macro_slot` |
| `include` | `call` / `stage1` | - | `(uri: str)` | `agents-workflow.macro_include` |
| `literal` | `span` / `stage2` | `false` | `()` | `agents-workflow.macro_literal` |
| `if` | `span` / `stage2` | `true` | `(target="", module="", has_skill="", config="", value=true, expect=true)` | `agents-workflow.macro_if` |
| `path` | `call` / `stage2` | - | `(uri: str, base="project://")` | `agents-workflow.macro_path` |
| `locale` | `call` / `stage2` | - | `(key: str, **kwargs)` | `agents-workflow.macro_locale` |
| `lang` | `call` / `stage2` | - | `(mode="tag")`（`tag` \| `directive` \| `chain`） | `agents-workflow.macro_lang` |
| `num` | `call` / `stage2` *(post-pruning)* | - | `(group="", style="")`（`arabic`\|`alpha`\|`ALPHA`\|`roman`\|`ROMAN`\|`greek`\|`GREEK`\|`circled`） | `agents-workflow.macro_num` |
| `skill` | `call` / `stage2` | - | `(id: str, raw=false)` | `agents-workflow.macro_skill` |
| `task` | `call` / `stage2` | - | `(id: str, detail="cmd", alias=true)` | `agents-workflow.macro_task` |
| `aw.workflows_catalog` | `call` / `stage2` | - | `()` | `agents-workflow.macro_workflows_catalog` |

- **7 組已註冊方言鍵（`locales/definition.json`）**：`agent_tool.view_file`、`agent_tool.file_read_range`、`agent_tool.file_edit`、`agent_tool.grep_search`、`agent_tool.run_command`、`agent_tool.shell_bg_daemon`、`agent_syntax.skill_trigger`（參數 `name`）。

### 4 個內建宿主目標（`targets`）

| Target ID | `dialect` | `skills_dir` | `supports_disable_model_invocation` | `entries` (`mode: inject`) | 技能觸發前綴 |
| :--- | :--- | :--- | :---: | :--- | :---: |
| `antigravity` *(預設)* | `nouns-antigravity` | `project://.agents/skills` | `true` | `project://AGENTS.md` | `/{name}` |
| `claude` | `nouns-claude` | `project://.claude/skills` | `true` | `project://CLAUDE.md` | `/{name}` |
| `opencode` | `nouns-opencode` | `project://.opencode/skills` | `false` | `project://AGENTS.md` | `@{name}` |
| `codex` | `nouns-codex` | `project://.agents/skills` | `false` | `project://AGENTS.md` | `${name}` |

## 5. 插槽總表（15 基座 + 14 軟體研發）與內建資產清冊

### 15 個 `agents-workflow` 基座插槽

- **全域與操作手冊 (7)**：`PROJECT_ROLE_AND_BOUNDARIES`、`AGENTS_SKILL_ROUTING`、`AGENTS_STANDARDS`、`WORKFLOW_CONTEXTINIT`、`AGENTS_CLI_GUIDE`、`HOW_TO_YSCB_MODULES`、`HOW_TO_CONFIG_MODULES`。
- **計畫與元技能 (8)**：`PLAN_PREFLIGHT_CHECKS`、`PLAN_SELECTION_HINTS`、`WORKFLOW_DISCUSS_GUIDES`、`WORKFLOW_REVISION_GUIDES`、`AUTO_DOMAIN_RULES`、`RESEARCH_DOMAIN_GUIDES`、`SKILL_CREATOR_STANDARDS`、`SKILL_AUDIT_STANDARDS`。

### 14 個 `agents-workflow-coding` 專案插槽

- **階段客製指引 (9)**：`CODE_P01_GUIDES`、`CODE_P02_GUIDES`、`CODE_P03_GUIDES`、`CODE_P04_GUIDES`、`CODE_P05_GUIDES`、`CODE_P06_GUIDES`、`CODE_P07_GUIDES`、`CODE_ITERATE_GUIDES`、`CODE_PERF_LOOP_GUIDES`。
- **工具與品質標準 (5)**：`MANUAL_AST_TOOLS`、`MANUAL_AST_GUIDES`、`STANDARDS_TESTING_GUIDES`、`CODE_AUDIT_STANDARDS`、`TEST_AUDIT_STANDARDS`。

### 內建技能與工作流清冊

- **`agents-workflow` 17 顆基座技能**：`plan`、`auto`、`pause`、`continue`、`context-init`、`todo`、`roadmap`、`queue`、`discuss`、`manual-yscb-cli`、`how-to-yscb`、`how-to-config-yscb`、`blind-subagent`、`skill-creator`、`skill-audit`、`workflow-research`、`workflow-batch`。
- **`agents-workflow` 11 步階 / 2 工作流**：獨立步階 `aw.discuss`、`aw.revision`、`aw.handoff`、`aw.todo`、`aw.sub-plan`、`aw.close`；工作流 `aw.research`（`aw.research-frame` $\to$ `aw.research-analyze` $\to$ `aw.research-conclude`）、`aw.batch`（`aw.batch-plan` $\to$ `aw.batch-review`）。
- **`agents-workflow-coding` 7 顆技能**：`manual-ast`、`standards-testing`、`code-audit`、`test-audit`、`workflow-code-full`、`workflow-code-iterate`、`workflow-code-perf-loop`（並跨模組掛載 `plan/references/*`、`auto/references/code_auto_fastpath.md`、`standards-docs/references/coding-docs.md`）。
- **`agents-workflow-coding` 11 步階 / 3 工作流**：`code.full`（`code.p01`–`code.p07`）、`code.iterate`（`code.iterate-dev` $\to$ `code.p06` $\to$ `code.p07`）、`code.perf-loop`（`code.perf-preflight` $\to$ `code.perf-run` $\to$ `code.perf-review`）。

## 6. 11 支軟體研發門禁與 `check_coding_docs` 查表

| Task ID（`agents-workflow-coding.*`） | 鎖定 (`lock`) | 綁定步階／擴充點 | 關鍵違規類別碼 |
| :--- | :---: | :--- | :--- |
| `gate_p01` | 預設 | `code.p01` | `ID_MATRIX`、`CONFLICT`、`INVALID_CARRIER` |
| `gate_p02` | 預設 | `code.p02` | `COMPANION`、`CONFLICT`、`INVALID_CARRIER` |
| `gate_p03` | 預設 | `code.p03` | 模板結構與佔位符檢核 |
| `gate_p04` | 預設 | `code.p04` | `COMPANION`、`TRACEABILITY` |
| `gate_p05` | 預設 | `code.p05` | `BACKPROP` |
| `gate_p06` | 預設 | `code.p06` | `ID_MATRIX`、`TEST_EXECUTION`、`TRACEABILITY`、`UNCHECKED_ITEM`、`UX_VERDICT`、`SIGN_OFF` |
| `gate_p07` | 預設 | `code.p07` | 模板結構與核對項 |
| `prepare_iterate_dev` | 預設 | `code.iterate-dev` (`prepare`) | 新建或原地無痛升級 `revision_log.md`（補齊 `§0`/`§2`） |
| `gate_iterate_dev` | 預設 | `code.iterate-dev` | `EMPTY`、`EMPTY_FIELD`、`SECTION_STRUCTURE`、`SIGN_OFF` |
| `gate_perf_preflight` | 預設 | `code.perf-preflight` | `TESTING_DISABLED`、`PREFLIGHT_READINESS`、`STOP_CONDITION`、`PREFLIGHT_ABORTED`、`SIGN_OFF` |
| `gate_perf_run` | 預設 | `code.perf-run` | `COMPANION`、`EMPTY`、`EXPERIMENT_LOG`、`LOOP_ACTIVE` |
| `gate_perf_review` | 預設 | `code.perf-review` | `TEMP_GOAL_RESIDUAL`、`REGRESSION_EVIDENCE`、`EMPTY`、`REVIEW_REJECTED`、`SIGN_OFF` |
| `check_coding_docs` | `None` | `knowledge-db.checkers` (`coding.spec_companion`) | `CUSTOM_RULE:coding.missing_spec` |

## 7. 公開 SDK 匯出總表

- **`yscb.agents_workflow.sdk`**：
  - **組態與 Contributes DTO**：`AwConfig`、`AwPathsConfig`、`AssetSpec`、`SkillSpec`、`TokenSpec`、`InsertSpec`、`MacroParamSpec`、`MacroSpec`、`EntryProjectionSpec`、`TargetSpec`、`StepRefsSpec`、`StepOutputSpec`、`StepSpec`、`WireSpec`、`WorkflowSpec`、`AW_PACKAGING_EXTENSION_POINTS`、`AW_WORKFLOW_EXTENSION_POINTS`、`AW_ALL_EXTENSION_POINTS`。
  - **巨集與計畫鉤子 DTO**：`MacroLiteral`、`EnclosingRegion`、`GateVerdict`、`MacroSpanBranch`、`MacroCallItem`、`MacroDiagnostic`、`MacroEvalRequest`、`MacroEvalResult`、`LedgerStepSnapshot`、`PlanGateIssue`、`PlanPrepareRequest`/`Result`、`PlanGateRequest`/`Result`、`PlanResumeRequest`/`Result`。
  - **跨模組服務、事件與純函式**：`AW_VERIFY_MARKDOWN_REF`（`VerifyMarkdownInput` $\to$ `VerifyMarkdownOutput`）、`AW_STEP_PASSED_EVENT`（`AwStepPassedPayload`）、`AW_PLAN_COMPLETED_EVENT`（`AwPlanCompletedPayload`）、`AW_PLAN_ARCHIVED_EVENT`（`AwPlanArchivedPayload`）、`strip_fenced_code_blocks`、`mask_fenced_code_lines`、`extract_active_requirement_ids`。
- **`yscb.agents_workflow_coding.sdk`**：`AwCodingConfig`。
