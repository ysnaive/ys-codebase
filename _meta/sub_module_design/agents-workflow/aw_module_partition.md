# `agents-workflow` 2.0 家族三模組職責與資產切分總表 (`aw_module_partition.md`)

> **涵蓋模組**：`agents-workflow`（通用微內核）、`agents-workflow-coding`（軟體研發能力包）、`agents-workflow-session-audit`（摩擦審計與迭代評測包）
> **配套規格**：`aw_plan_mechanism.md`、`aw_plan_scenarios.md`、`aw_packaging_mechanism.md`、`aw_packaging_scenarios.md`、`aw_coding.md`
> **狀態**：`v2.0 定案版 — 基座徹底去領域化 + 二元研發分流 + 二級調研路由與差量插隊 + 純四態產物簽核門禁`

## 1. 執行期引擎、CLI 指令面與組態／底座貢獻切分表

| 維度項目 | `agents-workflow`（通用微內核） | `agents-workflow-coding`（軟體研發能力包） | `agents-workflow-session-audit`（摩擦審計與迭代評測包） |
| :--- | :--- | :--- | :--- |
| **Python 核心引擎** | Plan DAG 狀態機（支援 `Composite@{param}` 參數廣播與純四態貪婪推進）、`changelog.md` 帳本引擎、雙階段巨集編譯器（復用 `ast` 內建 `markdown` L0 解析 + 8 顆基礎巨集 `@task`）、三層物化發布器、公開 `yscb.agents_workflow.sdk`（含 `AW_VERIFY_MARKDOWN_REF` Markdown CST 檢核服務、`scaffold_outputs` / `check_outputs` 通用雙鉤子）及內部私有原位替換器（`_byte_patch`） | 軟體工程 `code.P01~P07`（相容獨立分檔與一般化 `P{XX}-{YY}_auto.md` 區段合併防裂腦）及 `code.research` 差量查證節點（`code.r_verify_api`、`code.r_impact`）共 9 支純唯讀門禁 `@task` | `Core 2.0 FlightLog`（`cache://logs/`）與對話軌跡摩擦訊號提取引擎、技能迭代 A/B 評測統計引擎 |
| **CLI 指令面** | `plan`、`todo`、`roadmap`、`queue`、`workflow`、`compile`、`release`、`target`、`list`（原 1.x `init` 由 `target` + `release` 取代） | 無獨立頂層 CLI（全數掛載為 Plan 節點與門禁 `@task`） | `session-trace`（及迭代評測統計子命令） |
| **`Config` Schema** | `AwConfig`（`release_targets`、`language`、`skill_prefix`、`skill_postfix`、`enable_entry_projection`、`paths`） | `AwCodingConfig`（`subagents: off \| manual \| auto`，專責控制軟體研發 SOP 與雙 optimizer 內是否啟用子代理委派條文） | `AwSessionAuditConfig`（摩擦門檻、宿主軌跡來源等審計評測參數） |
| **`Contributes` 契約** | 定義公開擴充點（`actions`、`composites`、`wires`、`skills`、`standards`、`templates`、`tokens`、`inserts`、`macros`、`targets`）；向 `core` 貢獻 `workflow.{plans,archived,roadmap,docs}` / `standard` / `template` URI、`docs`/`plans`/`readonly`/`gitignore` 空間與 `locales`；向 `dev` 貢獻 `check_validators`（`optional` 選配依賴，零硬依賴） | 向 `agents-workflow` 貢獻 `code.full` 與 `code.research` 節點／複合流／頂層 `wires`、`CodeQualityStandards.md`、8 份研發模板、3 顆軟體品質技能，以及跨模組掛載之參考檔與領域插槽片段（僅依賴 `core` + `agents-workflow`） | 向 `agents-workflow` 貢獻 `session-audit` 技能、路由列，以及掛載至 `skill-optimizer` / `skill-creator` 之進階迭代評測附屬檔案 |

## 2. Plan 工作流節點（`actions` / `composites`）切分表

| 節點類型 | `agents-workflow`（通用微內核） | `agents-workflow-coding`（軟體研發能力包） | `agents-workflow-session-audit` |
| :--- | :--- | :--- | :--- |
| **功能節點 (`actions`)** | 單步節點：`aw.discuss`、`aw.revision`、`aw.handoff`、`aw.todo`；通用調研 5 步節點：`aw.research_frame`、`aw.research_evidence`、`aw.research_analyze`、`aw.research_challenge`、`aw.research_conclude` | 標準研發 7 步節點：`code.P01`～`code.P07`；軟體調研差量查證 2 步節點：`code.r_verify_api`、`code.r_impact`（輕量單步研發統一由基座 `aw.revision` 搭配領域插槽承接） | 無強制主幹節點（選配提供獨立評測／審計節點） |
| **複合流程 (`composites`) 與頂層 `wires`** | `aw.research`（串聯 `aw.research_frame`～`aw.research_conclude`，對頂層主表隱藏、由 `/research` 二級調研路由表調度，統一產出 `R{NN}_{topic}.md`） | `code.full`（串聯 `code.P01`～`code.P07`）、`code.research`（以 `chain: ["aw.research"]` 繼承通用 5 步，並由頂層 `wires` 以 `scope: ["code.research"]` 差量織入 `code.r_verify_api` 與 `code.r_impact`） | 無 |

## 3. 中央工程規範（`Standards`）與計畫模板（`Templates`）切分表

| 資產類別 | `agents-workflow` | `agents-workflow-coding` | `agents-workflow-session-audit` |
| :--- | :--- | :--- | :--- |
| **`Standards`（共 6 份）** | `AgentsStandards.md`、`SubagentStandards.md`、`BlindSubagentStandards.md`（常駐通用）、`SkillDesignStandards.md`、`YscbSkillDesignToolStandards.md` | `CodeQualityStandards.md` | 無（或選配評測基準規範） |
| **`Templates`（共 15 份：基座 7 + `aw-coding` 8）** | `changelog.tmpl.md`、`discuss.tmpl.md`、`RXX_research_report.tmpl.md`（5 章節對齊 `aw.research_frame`～`aw.research_conclude`，產出 `R{NN}_{topic}.md`）、`handoff.tmpl.md`、`revision_log.tmpl.md`、`roadmap.tmpl.md`、`todo.tmpl.md` | `P01_requirements_spec.tmpl.md`、`P02_architecture_plan.tmpl.md`、`P03_api_spec.tmpl.md`、`P04_implementation_plan.tmpl.md`、`P05_task.tmpl.md`、`P06_test_plan.tmpl.md`、`P07_walkthrough.tmpl.md`、`PXX-YY_auto.tmpl.md`（一般化 `01 <= XX < YY <= 05` 區段合併模板） | 無（或選配 `session_audit.tmpl.md`） |

## 4. Agent 技能（`Skills` 主體與跨模組掛載伴隨檔）切分表

| 功能分組 | `agents-workflow`（18 顆零領域偏見通用技能） | `agents-workflow-coding`（3 顆高純度軟體技能 + 跨模組掛載） | `agents-workflow-session-audit`（1 顆獨立技能 + 跨模組掛載） |
| :--- | :--- | :--- | :--- |
| **計畫生命週期與通用協作** | `workflow-sop`（唯一被動工作流 SOP，含通用 `references/{discuss,revision,handoff}.md`）、`new-plan`、`auto`（通用連續推進骨架）、`discuss`、`research`（含二級調研路由表與通用 `references/research.md`）、`pause`、`continue`、`roadmap`、`todo`、`queue`（2.0 新增選配佇列）、`blind-subagent`（常駐通用手動工具） | 跨模組掛載至 `workflow-sop/references/`：`code_p01_requirements.md`～`code_p07_walkthrough.md`（共用 `workflow-sop` 單一被動入口）；跨模組掛載至 `research/references/`：`code_research_guides.md`；並向 `workflow-sop`、`new-plan`、`auto`、`research` 插槽注入軟體工程規則 | 無 |
| **知識庫、代碼品質與測試治理** | `documentation`（通用 `plans/` 過程凍結 vs. `docs/` 現況 SSOT 架構與 `references/author_guide_and_checklist.md`） | `testing-sop`（輕量被動六大測試鐵律）、`code-optimizer`（`B-Strict` 存量業務代碼 `D1~D5` 診斷與 `S1~S6` 無損重構）、`test-optimizer`（`B-Strict` 存量測試集 `T-01~T-06` 體檢與子系統 1:1 歸戶純化）；並向 `documentation` 注入 Docstring 與軟體中觀情境 | 無 |
| **環境上手與 CLI 導航** | `context-init`、`yscb-cli-guide`（去 1.x `server` 遺留）、`how-to-yscb`、`how-to-config-yscb` | 無獨立技能（透過 `inserts` 向 `AGENTS_SKILL_ROUTING`、`HOW_TO_YSCB_MODULES`、`HOW_TO_CONFIG_MODULES` 注入速查與體檢片段） | 無（透過 `inserts` 注入模組速查片段） |
| **技能建置、調優與摩擦審計** | `skill-creator`（主體 `SKILL.md` ＋ `references/extension-guide.md`）、`skill-optimizer`（主體 `SKILL.md` ＋ `references/audit-rubric.md`、`refactoring-patterns.md`） | 無 | 獨立技能：`session-audit`；跨模組掛載至 `skill-optimizer`（及 `skill-creator` 插槽）：`references/ab-eval-guide.md` 與摩擦數據驅動迭代評測體系 |

## 5. Stage 1 命名擴充插槽（`Tokens`，共 28 個）歸屬切分表

| 插槽作用域 | `agents-workflow`（17 個通用擴充錨點） | `agents-workflow-coding`（10 個軟體研發擴充錨點） | `agents-workflow-session-audit`（1 個） |
| :--- | :--- | :--- | :--- |
| **全域憲法與環境導航** | `PROJECT_ROLE_AND_BOUNDARIES`、`AGENTS_SKILL_ROUTING`、`AGENTS_STANDARDS`、`WORKFLOW_CONTEXTINIT`、`AGENTS_CLI_GUIDE`、`HOW_TO_YSCB_MODULES`、`HOW_TO_CONFIG_MODULES` | 無 | 無 |
| **通用工作流、立項、連續推進、調研與文檔骨架** | `WORKFLOW_PLAN_TYPES`、`WORKFLOW_DISCUSS_GUIDES`、`WORKFLOW_REVISION_GUIDES`、`NEW_PLAN_PREFLIGHT_CHECKS`、`NEW_PLAN_ROUTING_RULES`、`AUTO_DOMAIN_RULES`、`RESEARCH_TYPES`、`DOCUMENTATION_DOMAIN_GUIDES` | 無（作為上述 8 個通用插槽的消費注入方） | 無 |
| **技能建置、軟體研發階段與專項品管** | `SKILL_CREATOR_STANDARDS`、`SKILL_OPTIMIZER_STANDARDS` | `CODE_P01_GUIDES` ～ `CODE_P07_GUIDES`（共 7 個單階段宿主專案擴充點）、`TESTING_SOP_STANDARDS`、`CODE_OPTIMIZER_STANDARDS`、`TEST_OPTIMIZER_STANDARDS` | `SESSION_AUDIT_STANDARDS` |
